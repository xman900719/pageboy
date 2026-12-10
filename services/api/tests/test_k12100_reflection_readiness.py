from types import SimpleNamespace as NS
import unittest
from shutong.school_exam_pipeline import _reflection_readiness


def exam(**kw):
    return NS(**dict(dict(id="exam", subject="all", confirmed_by_user=True, external_exam_id="platform-id", exam_date="2026-11-12"), **kw))


def item(id="q", **kw):
    defaults = dict(id=id, confirmed_by_user=True, earned_points=0, max_points=2, scope_excluded=False,
                    stem_text="synthetic question", stem_state="confirmed", structured_content={}, question_kind="objective",
                    correct_answer_text="A", student_answer_text="B", answer_states={"correct_answer_state":"verified_official"}, backfill_conflicts=[])
    return NS(**dict(defaults, **kw))


class ReflectionReadinessTest(unittest.TestCase):
    def test_separate_pending_counts(self):
        rows=[item("a"),item("b", question_kind="subjective", student_answer_text=None, correct_answer_text=None),
              item("c",scope_excluded=True),item("d",earned_points=2),item("e",stem_state="vision_draft",backfill_conflicts=[{"resolved":False}])]
        r=_reflection_readiness(exam(),rows,{"b":{"handwriting_crop"}})
        self.assertEqual((r["eligible"],r["complete"],r["excluded"],r["pending_stem"],r["pending_correct"],r["pending_actual"],r["conflicts"]),(3,1,1,1,1,0,1))
        self.assertTrue(r["ready"]); self.assertFalse(r["all_complete"])

    def test_image_only_and_subjective_missing_crop(self):
        row=item(question_kind="subjective",structured_content={"render_mode":"image_fallback"})
        r=_reflection_readiness(exam(),[row],{})
        self.assertEqual((r["pending_stem"],r["pending_actual"]),(1,1))
        self.assertFalse(r["all_complete"])
        self.assertTrue(_reflection_readiness(exam(),[row],{"q":{"stem_fallback_crop","handwriting_crop"}})["all_complete"])

    def test_confirmation_gate_and_unknown_kind(self):
        self.assertFalse(_reflection_readiness(exam(confirmed_by_user=False),[item()],{})["ready"])
        self.assertFalse(_reflection_readiness(exam(external_exam_id=None),[item()],{})["ready"])
        self.assertFalse(_reflection_readiness(exam(),[item(confirmed_by_user=False)],{})["ready"])
        self.assertFalse(_reflection_readiness(exam(),[],{})["all_complete"])
        self.assertEqual(_reflection_readiness(exam(),[item(question_kind="unknown")],{})["pending_kind"],1)

    def test_missing_correct_answer_state_not_complete(self):
        self.assertEqual(_reflection_readiness(exam(),[item(answer_states={})],{})["pending_correct"],1)
        self.assertTrue(_reflection_readiness(exam(),[item(answer_states={"correct_answer_state":"verified_manual"})],{})["all_complete"])

    def test_full_score_no_reflection_required(self):
        r=_reflection_readiness(exam(),[item(earned_points=2)],{})
        self.assertEqual(r["eligible"],0); self.assertTrue(r["all_complete"])


if __name__ == "__main__": unittest.main(verbosity=2)
