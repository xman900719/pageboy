import base64
import hashlib
from datetime import date
from io import BytesIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PIL import Image
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from shutong import models as m
from shutong import k12100_reflection_materials as service
from shutong import school_paper_llm as llm, school_paper_parser as parser, school_paper_vision as vision


def png(size=(775,1080)):
    buf=BytesIO(); Image.new('RGB',size,'white').save(buf,format='PNG'); return buf.getvalue()


def digest(data): return hashlib.sha256(data).hexdigest()


class StrictStemTest(unittest.TestCase):
    def extract(self, entries, labels=('2(1)',)):
        raw=png((800,1000)); frame={'attachment_id':'paper','filename':'数学试卷.pdf','page':1,'masked_header':False,'data_url':'data:image/png;base64,'+base64.b64encode(raw).decode()}
        att={'id':'paper','filename':'数学试卷.pdf','category':'exam_paper','media_type':'application/pdf','relative_path':None,'data':b'%PDF-synthetic'}
        cfg=SimpleNamespace(timeout_seconds=1,vision_model='synthetic')
        with patch.object(vision,'render_masked_pages_for_vision',return_value=[frame]), patch.object(llm,'_post_deepseek_json',return_value={'stems':entries}):
            return parser.extract_lost_item_stems_with_deepseek(subject='math',attachments=[att],lost_labels=list(labels),cfg=cfg,strict_reflection=True)

    def row(self, **kw):
        return dict(question_label='2(1)',stem='计算数值。',confidence='high',student_answer='不得采纳的合成作答',page_index=1,question_bbox=[100,100,500,600],**kw)

    def test_original_only_and_full_question_crop(self):
        result=self.extract([self.row()])['2(1)']; self.assertIsNone(result['student_answer_text'])
        self.assertEqual([a['asset_kind'] for a in result['derived_crops']],['stem_fallback_crop'])
        self.assertEqual(result['derived_crops'][0]['source_attachment_id'],'paper')

    def test_wrong_child_duplicate_page_and_geometry(self):
        for change in ({'question_label':'2(2)'},{'page_index':2},{'page_index':None},{'question_bbox':[0,0,1000,1000]},{'question_bbox':[100,100,1100,600]}):
            self.assertEqual(self.extract([{**self.row(),**change}]),{})
        self.assertEqual(self.extract([self.row(),self.row()]),{})

    def test_image_only_draft(self):
        result=self.extract([{**self.row(),'stem':''}])['2(1)']; self.assertEqual(result['stem_text'],'原题见图')
        self.assertEqual(result['structured_content']['render_mode'],'image_fallback')


class MaterialORMTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.engine=create_engine('sqlite+pysqlite:///:memory:')
        self.addCleanup(self.engine.dispose)
        for cls in (m.SchoolExam,m.SchoolExamItem,m.SchoolPaperAttachment,m.SchoolExamPaper,m.SchoolExamReport,m.SchoolExamReportAttachment,m.SchoolExamItemAsset):
            cls.__table__.create(self.engine)
        self.db=Session(self.engine,expire_on_commit=False); self.addCleanup(self.db.close)
        self.exam=m.SchoolExam(id='exam',learner_id='owner',subject='all',exam_date=date(2026,10,10),title='虚构校考',external_exam_id='E1',earned_points=0,max_points=6,confirmed_by_user=True)
        self.db.add(self.exam)
        self.objective=m.SchoolExamItem(id='q1',school_exam_id='exam',question_label='数学·1',knowledge_id='unmapped',earned_points=0,max_points=2,scoring_origin='manual_entry',confirmed_by_user=True,scope_excluded=False,question_kind='objective',external_question_id='Q1',student_answer_text='B',correct_answer_text='A')
        self.subjective=m.SchoolExamItem(id='q2',school_exam_id='exam',question_label='数学·2',knowledge_id='unmapped',earned_points=0,max_points=4,scoring_origin='manual_entry',confirmed_by_user=True,scope_excluded=False,question_kind='subjective',external_question_id='Q2')
        self.db.add_all([self.objective,self.subjective])
        self.raw_paper=b'%PDF-synthetic'; self.raw_card=png(); self.derived=png((120,80))
        ph=digest(self.raw_paper); ch=digest(self.raw_card)
        self.paper=m.SchoolPaperAttachment(id='paper',school_exam_id='exam',owner_id='owner',filename='数学试卷.pdf',media_type='application/pdf',sha256=ph,byte_size=len(self.raw_paper),storage_key='a'*32,category='exam_paper')
        self.card=m.SchoolPaperAttachment(id='card',school_exam_id='exam',owner_id='owner',filename='报告答题卡-math-第10页.png',media_type='image/png',sha256=ch,byte_size=len(self.raw_card),storage_key='b'*32,category='answer_sheet')
        self.db.add_all([self.paper,self.card,m.SchoolExamPaper(id='paper-link',learner_id='owner',sha256=ph,filename=self.paper.filename,media_type='application/pdf',byte_size=len(self.raw_paper),storage_key='a'*32,source_ref='synthetic',header_fields={'subject':'math'},match_state='EXACT_MATCH',school_exam_id='exam')])
        self.db.add(m.SchoolExamReport(id='report',learner_id='owner',sha256='c'*64,filename='报告.pdf',media_type='application/pdf',byte_size=10,storage_key='c'*32,source_ref='k12100/synthetic',external_exam_id='E1',exam_date='2026-10-10',match_state='EXACT_MATCH',linked_exam_ids=[{'exam_id':'exam','subject':'math'}],answer_card_pages={'math':[10]}))
        self.db.add(m.SchoolExamReportAttachment(id='report-card',report_id='report',learner_id='owner',subject='math',page_number=10,filename='答题卡.png',media_type='image/png',byte_size=len(self.raw_card),storage_key='d'*32,sha256=ch,rotation=0))
        self.db.commit()
        self.records=[dict(canonical_label='数学·1',external_question_id='Q1',subject_cn='数学',scope_excluded=False,question_kind='objective',earned_points=0,max_points=2,page_painting_vos=[]),dict(canonical_label='数学·2',external_question_id='Q2',subject_cn='数学',scope_excluded=False,question_kind='subjective',earned_points=0,max_points=4,page_painting_vos=[dict(page=1,x=200,y=400,w=120,h=80)])]

    def extract(self,**kw):
        self.assertTrue(kw['strict_reflection']); self.assertEqual([a['id'] for a in kw['attachments']],['paper'])
        return {label:dict(stem_text='计算数值。',structured_content={'render_mode':'structured','options':[]},derived_crops=[dict(asset_kind='stem_fallback_crop',png_bytes=self.derived,bbox_json={'page':1,'bbox_norm':[100,100,500,500]},source_attachment_id='paper')]) for label in kw['lost_labels']}

    def run_sync(self, text='数学答题卡 第1页共1页'):
        with patch.object(service.incremental,'_extract_bundle_records',return_value=self.records), \
             patch.object(service.files,'private_root',return_value=Path(self.temp.name)), \
             patch.object(service.files,'load_blob',side_effect=lambda a:self.raw_paper if a.id=='paper' else self.raw_card), \
             patch.object(parser,'_detect_upright_rotation',return_value=(0,text,[])), \
             patch.object(parser,'detect_answer_sheet_inner_box',return_value=(0,0,775,1080)), \
             patch.object(parser,'crop_answer_sheet_regions_locally',return_value=(self.derived,dict(ok=True,upright_rotate=0,inner_box=[0,0,775,1080],crop_box=[200,400,320,480]))) as crop, \
             patch.object(parser,'load_vision_config',return_value=object()), \
             patch.object(parser,'extract_lost_item_stems_with_deepseek',side_effect=self.extract) as vision:
            res=service.run_material_backfill(self.db,self.exam,{})
            return res,vision.call_count,crop.call_count

    def test_actual_orm_fill_repeat_and_draft(self):
        first,vision,crop=self.run_sync(); self.assertEqual((first['stem_drafts_added'],first['handwriting_assets_added'],vision,crop),(2,1,1,1))
        self.assertEqual(self.objective.stem_state,'vision_draft'); self.assertEqual(self.subjective.stem_state,'vision_draft')
        self.assertEqual((self.objective.earned_points,self.objective.student_answer_text,self.objective.correct_answer_text),(0,'B','A'))
        self.assertIsNone(self.subjective.correct_answer_text)
        self.assertEqual(len(list(self.db.scalars(select(m.SchoolExamItemAsset)))),3)
        second,vision,crop=self.run_sync(); self.assertEqual((second['stem_drafts_added'],second['handwriting_assets_added'],vision,crop),(0,0,0,0))
        self.assertEqual(len(list(Path(self.temp.name).iterdir())),3)

    def test_wrong_subject_and_page_do_not_crop(self):
        for header in ('英语答题卡第1页共1页','数学答题卡第2页共2页'):
            result,_,crop=self.run_sync(header); self.assertEqual(crop,0); self.assertEqual(result['handwriting_assets_added'],0)
            self.assertTrue(any(p['reason']=='handwriting_source_or_crop_unverified' for p in result['pending']))

    def test_score_conflict_blocks_material(self):
        self.records[1]['earned_points']=1
        result,_,crop=self.run_sync(); self.assertEqual(crop,0); self.assertIsNone(self.subjective.stem_text)
        self.assertTrue(any(p['item_id']=='q2' and p['reason']=='source_identity_or_score_unverified' for p in result['pending']))

    def test_concurrent_manual_edit_is_preserved(self):
        token,expected=service._stem_claim(self.db,self.objective)
        self.objective.stem_text='人工核对题干'; self.objective.stem_state='confirmed'; self.objective.stem_source='owner_edited'; self.db.commit()
        result=service._save_material(self.db,self.exam,self.objective,stem={'stem_text':'不得覆盖','structured_content':{}},crops=[],claim=token,expected=expected)
        self.assertEqual(result,0); self.assertEqual(self.objective.stem_text,'人工核对题干')


if __name__=='__main__': unittest.main(verbosity=2)
