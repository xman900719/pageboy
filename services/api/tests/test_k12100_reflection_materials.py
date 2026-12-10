import hashlib
from io import BytesIO
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from PIL import Image
from shutong import k12100_reflection_materials as service


def png(size):
    out=BytesIO(); Image.new('RGB', size, 'white').save(out,format='PNG'); return out.getvalue()


class BoundCropTest(unittest.TestCase):
    def setUp(self):
        self.raw=png((775,1080))
        self.exam=NS(id='e',learner_id='owner')
        self.item=NS(school_exam_id='e',question_label='数学·1',confirmed_by_user=True,scope_excluded=False,earned_points=0,max_points=2,question_kind='subjective',external_question_id='Q1')
        self.record=dict(canonical_label='数学·1',external_question_id='Q1',question_kind='subjective',earned_points=0,max_points=2,page_painting_vos=[dict(page=1,x=200,y=400,w=150,h=120)])
        self.att=NS(id='s',school_exam_id='e',owner_id='owner',category='answer_sheet',sha256=hashlib.sha256(self.raw).hexdigest())

    def run_crop(self, page=1, canvas=(775,1080), data=None, meta=None):
        with patch.object(service.files,'load_blob',return_value=self.raw) as read, patch.object(service.parser,'crop_answer_sheet_regions_locally',return_value=(data or png((180,150)),meta or dict(ok=True,upright_rotate=0,inner_box=[0,0,775,1080],crop_box=[180,380,360,530]))) as crop:
            result=service.crop_bound_answer_page(self.exam,self.item,self.record,self.att,page_number=page,canvas_size=canvas)
            return result,read.call_count,crop.call_count

    def test_bound_page(self):
        (data,meta),r,c=self.run_crop(); self.assertTrue(data); self.assertTrue(meta['ok']); self.assertEqual((r,c),(1,1)); self.assertEqual(meta['source_sha256'],self.att.sha256)
    def test_wrong_exam_scope_and_scores(self):
        self.item.scope_excluded=True; self.assertEqual(self.run_crop()[1:],(0,0))
        self.item.scope_excluded=False; self.record['earned_points']=1; self.assertEqual(self.run_crop()[1:],(0,0))
        self.record['earned_points']=0; self.att.school_exam_id='other'; self.assertEqual(self.run_crop()[1:],(0,0))
    def test_bad_geometry(self):
        for page,canvas in [(0,(775,1080)),(2,(775,1080)),(1,(1,1))]: self.assertEqual(self.run_crop(page,canvas)[1:],(0,0))
        for x in [-1,700,float('nan'),True]:
            self.record['page_painting_vos'][0]['x']=x; self.assertEqual(self.run_crop()[1:],(0,0))
    def test_hash_and_privacy_and_full_sheet(self):
        valid=self.att.sha256; self.att.sha256='0'*64; self.assertEqual(self.run_crop()[1:],(1,0)); self.att.sha256=valid
        (data,meta),_,_=self.run_crop(meta={'ok':False,'pii_hits':['SYNTHETIC-PRIVATE']}); self.assertIsNone(data); self.assertNotIn('SYNTHETIC-PRIVATE',str(meta))
        (data,meta),_,_=self.run_crop(data=self.raw); self.assertIsNone(data)

if __name__=='__main__': unittest.main(verbosity=2)
