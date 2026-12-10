from datetime import date
from pathlib import Path
import unittest
from unittest.mock import patch
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi import HTTPException
from shutong import models as m
from shutong import k12100_backfill as backfill
from shutong import k12100_reflection_sync as sync
from shutong import k12100_report_exchange as exchange


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target
    def start(self):
        self.target()


def bundle(score=0, eid='E1'):
    return {'status':'collected','exams':[{'examName':'月考','examDate':'2026-10-10','subjects':[
        {'subjectName':'数学','examId':eid,'smallQuestions':[{'id':'Q1','questionName':'1',
          'titleType':1,'score':score,'fullScore':2,'answer':'B','questionAnswer':'A'}]}]}]}


class ReflectionJobTests(unittest.TestCase):
    def setUp(self):
        self.engine=create_engine('sqlite+pysqlite:///:memory:',poolclass=StaticPool,
                                  connect_args={'check_same_thread':False})
        m.SchoolExam.__table__.create(self.engine)
        m.SchoolExamItem.__table__.create(self.engine)
        self.db=Session(self.engine,expire_on_commit=False)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        self.db.add(m.SchoolExam(id='exam-1',learner_id='owner',subject='all',exam_date=date(2026,10,10),
                                 title='本地完整名称',earned_points=0,max_points=2,confirmed_by_user=True,
                                 external_exam_id='E1'))
        self.db.add(m.SchoolExamItem(id='item-1',school_exam_id='exam-1',question_label='数学·1',
                                     knowledge_id='unmapped',earned_points=0,max_points=2,
                                     scoring_origin='manual_entry',confirmed_by_user=True))
        self.db.commit()
    def run_job(self, result=None, ready=True, owner='owner'):
        with patch.object(backfill,'get_k12100_runtime_status',return_value={'report_runner_ready':ready,'can_run_local':False}), \
             patch.object(backfill,'resolve_k12100_config_dir',return_value=Path('/synthetic/config')), \
             patch.object(exchange,'configured_root',return_value=Path('/synthetic/exchange')), \
             patch.object(backfill,'parse_secure_env_file',side_effect=AssertionError('credentials must not be read')), \
             patch.object(backfill.threading,'Thread',InlineThread), \
             patch.object(sync.materials,'run_material_backfill',return_value={'pending': [], 'stem_drafts_added':0, 'handwriting_assets_added':0}), \
             patch.object(exchange,'collect_reflection',return_value=result or (bundle(),None)) as collect:
            initial=sync.start_reflection_sync(self.db,owner=owner,exam_id='exam-1')
            job=backfill.get_k12100_sync_job(initial['job_id'])
            collect.assert_called_once_with(Path('/synthetic/exchange'),exam_name='本地完整名称',
                                            exam_date='2026-10-10',external_exam_id='E1')
        self.db.expire_all()
        return job
    def test_real_orm_fill_repeat_and_no_score_change(self):
        first=self.run_job()
        self.assertEqual(first['state'],'completed')
        self.assertEqual(first['reflection_result']['correct_answer_filled'],1)
        self.assertNotIn('exams',first['reflection_result'])
        row=self.db.get(m.SchoolExamItem,'item-1')
        self.assertEqual((row.earned_points,row.max_points,row.student_answer_text,row.correct_answer_text),(0,2,'B','A'))
        second=self.run_job()
        self.assertEqual(second['reflection_result']['filled'],0)
    def test_score_mismatch_no_write(self):
        job=self.run_job((bundle(score=1),None))
        self.assertEqual(job['state'],'failed')
        self.assertEqual(job['error_code'],'K12100_REFLECTION_NO_VERIFIED_MATCH')
        self.assertIsNone(self.db.get(m.SchoolExamItem,'item-1').correct_answer_text)
    def test_wrong_exam_no_write(self):
        job=self.run_job((bundle(eid='wrong'),None))
        self.assertEqual(job['state'],'failed')
        self.assertIsNone(self.db.get(m.SchoolExamItem,'item-1').correct_answer_text)
    def test_circuit_breaker_no_write(self):
        job=self.run_job((None,'K12100_CIRCUIT_BREAKER'))
        self.assertEqual(job['error_code'],'K12100_CIRCUIT_BREAKER')
        self.assertIsNone(self.db.get(m.SchoolExamItem,'item-1').correct_answer_text)
    def test_owner_guard(self):
        with self.assertRaises(HTTPException) as ctx:
            self.run_job(owner='other')
        self.assertEqual(ctx.exception.status_code,404)
    def test_runner_required(self):
        with self.assertRaises(HTTPException) as ctx:
            self.run_job(ready=False)
        self.assertEqual(ctx.exception.detail,'K12100_LOCAL_RUNNER_UNAVAILABLE')
    def test_missing_identity(self):
        self.db.get(m.SchoolExam,'exam-1').external_exam_id=None
        self.db.commit()
        with self.assertRaises(HTTPException) as ctx:
            self.run_job()
        self.assertEqual(ctx.exception.detail,'K12100_REFLECTION_IDENTITY_REQUIRED')

if __name__=='__main__': unittest.main(verbosity=2)
