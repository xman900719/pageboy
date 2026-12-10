from datetime import date
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock
from shutong import k12100_incremental_backfill as ib
from shutong import k12100_report_exchange as ex


def source(top=False):
    packet = {"examName":"月考", "examDate":"2026-10-10", "subjects":[{
        "subjectName":"数学", "examId":"E1", "smallQuestions":[{
            "id":"Q1", "questionName":"1", "titleType":1, "score":0, "fullScore":2,
            "answer":"B", "questionAnswer":"A"}]}]}
    if top:
        packet["examId"]="E1"
    return {"status":"collected","exams":[packet]}


def exam():
    return SimpleNamespace(id="e1",subject="all",title="本地完整名称",series_title=None,exam_date=date(2026,10,10),external_exam_id="E1")


class ReflectionIdentityTest(unittest.TestCase):
    def test_subject_identity_and_projection(self):
        target={"exam_name":"本地完整名称","exam_date":"2026-10-10","external_exam_id":"E1"}
        for top in (False, True):
            projected=ex._reflection_packet(source(top),target)
            self.assertEqual(projected["exams"][0]["subjects"][0]["examId"],"E1")
            self.assertEqual(ex._reflection_packet(projected,target),projected)
            self.assertTrue(ib._select_exam_subjects(projected,exam()))

    def test_conflict_and_missing_identity(self):
        target={"exam_name":"本地完整名称","exam_date":"2026-10-10","external_exam_id":"E1"}
        for case in ("wrong_id","conflict","missing","partial","wrong_date"):
            bundle=source(case=="conflict"); p=bundle["exams"][0]; s=p["subjects"][0]
            if case in ("wrong_id","conflict"): s["examId"]="E2"
            elif case=="missing": s.pop("examId")
            elif case=="partial": p["subjects"].append({"subjectName":"语文","smallQuestions":[{"id":"Q2"}]})
            else: p["examDate"]="2026-10-11"
            with self.assertRaises(ValueError): ex._reflection_packet(bundle,target)
            self.assertFalse(ib._select_exam_subjects(bundle,exam()))

    def test_no_id_requires_exact_name(self):
        target={"exam_name":"本地完整名称","exam_date":"2026-10-10","external_exam_id":""}
        with self.assertRaises(ValueError): ex._reflection_packet(source(),target)

    def test_verified_scores_block_before_answer_mutation(self):
        for changes in ({"earned_points":1.0},{"max_points":3.0},{"confirmed_by_user":False}):
            item=SimpleNamespace(id="i",question_label="数学·1",external_question_id=None,
                earned_points=0.,max_points=2.,confirmed_by_user=True,question_kind=None,scope_excluded=False,
                student_answer_text=None,correct_answer_text=None,answer_states=None,backfill_conflicts=None)
            for key,value in changes.items(): setattr(item,key,value)
            db=MagicMock(); db.execute.return_value.scalars.return_value.all.return_value=[item]
            result=ib.run_incremental_backfill(db,exam(),source(),require_verified_scores=True)
            self.assertEqual(result["blocked_matches"],1)
            self.assertIsNone(item.student_answer_text); self.assertIsNone(item.correct_answer_text)
            self.assertIsNone(item.external_question_id)

    def test_verified_fill_and_repeat(self):
        item=SimpleNamespace(id="i",question_label="数学·1",external_question_id=None,
            earned_points=0.,max_points=2.,confirmed_by_user=True,question_kind=None,scope_excluded=False,
            student_answer_text=None,correct_answer_text=None,answer_states=None,backfill_conflicts=None)
        db=MagicMock(); db.execute.return_value.scalars.return_value.all.return_value=[item]
        result=ib.run_incremental_backfill(db,exam(),source(),require_verified_scores=True)
        self.assertEqual(result["correct_answer_filled"],1)
        self.assertEqual(item.student_answer_text,"B"); self.assertEqual(item.correct_answer_text,"A")
        result=ib.run_incremental_backfill(db,exam(),source(),require_verified_scores=True)
        self.assertEqual(result["filled"],0); self.assertEqual(result["conflicts_added"],0)


if __name__=="__main__": unittest.main(verbosity=2)
