"""学校考试复盘完整性与主观题精准复盘优化（V2）后端门禁测试。"""

from __future__ import annotations

from datetime import date
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw
import pytest

from shutong import ai_tutor
from shutong import guidance
from shutong import k12100_incremental_backfill as ib
from shutong import models as m
from shutong import private_files as files
from shutong import school_paper_parser as parser
from shutong import special_training as p2
from shutong.database import get_db
from shutong.main import app


@pytest.fixture
def db_session(client):
    gen = app.dependency_overrides[get_db]()
    db = next(gen)
    try:
        yield db
    finally:
        gen.close()


def _make_exam_and_item(db, *, learner_id="owner", subject="math", label="数学·21", earned=2.0, max_pts=5.0, confirmed=True, scope_excluded=False, question_kind="subjective", knowledge_id="math.func.quadratic"):
    exam = m.SchoolExam(
        learner_id=learner_id,
        subject=subject,
        title="2026-11 期中考试",
        exam_date=date(2026, 11, 12),
        earned_points=85.0,
        max_points=100.0,
        confirmed_by_user=True,
    )
    db.add(exam)
    db.flush()
    item = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label=label,
        knowledge_id=knowledge_id,
        earned_points=earned,
        max_points=max_pts,
        scoring_origin="manual_entry" if confirmed else "ocr_draft",
        confirmed_by_user=confirmed,
        scope_excluded=scope_excluded,
        question_kind=question_kind,
        stem_text="已知二次函数 $y=x^2-2x$，求顶点坐标。",
        stem_state="confirmed",
        stem_source="vision",
    )
    db.add(item)
    db.commit()
    db.refresh(exam)
    db.refresh(item)
    return exam, item


def test_canonical_dedup_and_parent_child_guard(client, db_session):
    from shutong.main import _persist_draft_items

    exam, _ = _make_exam_and_item(db_session, label="数学·1", earned=2.0, max_pts=2.0)
    _make_exam_and_item_row = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label="数学·24",
        knowledge_id="math.geo.circle",
        earned_points=4.0,
        max_points=6.0,
        scoring_origin="manual_entry",
        confirmed_by_user=True,
    )
    db_session.add(_make_exam_and_item_row)
    db_session.commit()

    created, skipped = _persist_draft_items(
        db_session,
        exam,
        [
            {"question_label": "数学·第1题", "earned_points": 0.0, "max_points": 2.0},
            {"question_label": "数学·第24(1)题", "earned_points": 0.0, "max_points": 3.0},
            {"question_label": "数学·第29题", "earned_points": 0.0, "max_points": 5.0},
        ],
    )
    assert [c.question_label for c in created] == ["数学·29"]
    assert set(skipped) == {"数学·1", "数学·24(1)"}


def test_incremental_backfill_idempotent_and_conflict_preserving(db_session):
    exam, item = _make_exam_and_item(db_session, subject="physics", label="物理·17", earned=3.0, max_pts=6.0)
    item.correct_answer_text = "原人工答案"
    db_session.commit()

    bundle = {
        "examName": exam.title,
        "examDate": str(exam.exam_date),
        "subjects": [
            {
                "subjectName": "物理",
                "small_questions": [
                    {
                        "questionName": "第17题",
                        "questionId": "Q-PHY-17",
                        "titleType": "解答题",
                        "score": 4.0,
                        "fullScore": 6.0,
                        "answer": "R=10Ω",
                        "questionAnswer": "新平台答案",
                    }
                ],
            }
        ]
    }
    r1 = ib.run_incremental_backfill(db_session, exam, bundle, dry_run=False)
    assert r1["filled"] == 1
    assert r1["conflicts_added"] == 2  # correct_answer_text + earned_points

    db_session.refresh(item)
    assert item.external_question_id == "Q-PHY-17"
    assert item.question_kind == "subjective"
    assert item.student_answer_text == "R=10Ω"
    assert item.correct_answer_text == "原人工答案"
    assert item.earned_points == 3.0
    assert len(item.backfill_conflicts or []) == 2

    # 二次运行严格幂等
    r2 = ib.run_incremental_backfill(db_session, exam, bundle, dry_run=False)
    assert r2["filled"] == 0
    assert r2["conflicts_added"] == 0


def test_incremental_backfill_real_k12100_exams_structure_and_synthetic_upgrade(db_session):
    """验证真实 K12100 exams[].subjects[] 结构（整型 titleType=1/2、sq.id 对齐、K12-* 合成 ID 升级与计数拆分）。"""
    exam, obj_item = _make_exam_and_item(
        db_session,
        subject="all",
        label="英语·38",
        earned=0.0,
        max_pts=1.5,
        question_kind="subjective",  # R1 误判为 subjective
    )
    obj_item.external_question_id = "K12-synthetic-eng-38"
    sub_item = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label="语文·5",
        knowledge_id="chinese_cand.base.contextual_expression",
        earned_points=1.0,
        max_points=2.0,
        scoring_origin="manual_entry",
        confirmed_by_user=True,
        question_kind="objective",  # R1 误判为 objective
        external_question_id="K12-synthetic-chn-5",
    )
    db_session.add(sub_item)
    db_session.commit()

    real_shape_bundle = {
        "status": "collected",
        "exams": [
            {
                "examName": "无关场次",
                "examDate": "2025-09-01",
                "subjects": [
                    {
                        "subjectName": "英语",
                        "smallQuestions": [{"id": "999", "questionName": "38", "fullScore": 1.5, "score": 0.0}],
                        "cardPages": [{"page": 1, "questionVOS": [{"questionId": "999", "questionName": "38", "titleType": 1, "answer": "D", "questionAnswer": "A"}]}],
                    }
                ],
            },
            {
                "examName": exam.title,
                "examDate": "2026-11-12",
                "subjects": [
                    {
                        "subjectName": "英语",
                        "smallQuestions": [{"id": "2121239990038", "questionName": "38", "questionTypeName": "选择题", "fullScore": 1.5, "score": 0.0}],
                        "cardPages": [
                            {
                                "page": 1,
                                "questionVOS": [
                                    {"questionId": "2121239990038", "questionName": "38", "titleType": 1, "answer": "B", "questionAnswer": "C"}
                                ],
                            }
                        ],
                    },
                    {
                        "subjectName": "语文",
                        "smallQuestions": [{"id": "2121239990005", "questionName": "5", "questionTypeName": "填空", "fullScore": 2.0, "score": 1.0}],
                        "cardPages": [
                            {
                                "page": 1,
                                "questionVOS": [
                                    {"questionId": "2121239990005", "questionName": "5", "titleType": 2, "answer": None, "questionAnswer": None}
                                ],
                            }
                        ],
                    },
                ],
            },
        ],
    }

    res1 = ib.run_incremental_backfill(db_session, exam, real_shape_bundle, dry_run=False)
    assert res1["correct_answer_filled"] == 1
    assert res1["student_answer_filled"] == 1
    assert res1["metadata_updated_count"] == 4  # 2 external_id upgrades + 2 question_kind corrections

    db_session.refresh(obj_item)
    db_session.refresh(sub_item)
    assert obj_item.external_question_id == "2121239990038"
    assert obj_item.question_kind == "objective"
    assert obj_item.student_answer_text == "B"
    assert obj_item.correct_answer_text == "C"
    assert obj_item.answer_states["correct_answer_state"] == "verified_official"
    assert sub_item.external_question_id == "2121239990005"
    assert sub_item.question_kind == "subjective"
    assert sub_item.answer_states["correct_answer_state"] == "missing"

    # 二次运行 100% 幂等
    res2 = ib.run_incremental_backfill(db_session, exam, real_shape_bundle, dry_run=False)
    assert res2["filled"] == 0
    assert res2["correct_answer_filled"] == 0
    assert res2["conflicts_added"] == 0


def test_audit_and_clean_duplicates_protects_valid_info(db_session):
    exam, _ = _make_exam_and_item(db_session, label="数学·1", earned=2.0, max_pts=2.0)
    dup_invalid = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label="数学·第1题",
        knowledge_id="math.func.quadratic",
        earned_points=0.0,
        max_points=2.0,
        scoring_origin="ocr_draft",
        confirmed_by_user=False,
    )
    pc_child = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label="数学·第1(1)题",
        knowledge_id="math.func.quadratic",
        earned_points=0.0,
        max_points=3.0,
        scoring_origin="ocr_draft",
        confirmed_by_user=False,
    )
    db_session.add_all([dup_invalid, pc_child])
    db_session.commit()

    res = ib.audit_and_clean_duplicate_drafts(db_session, exam, dry_run=False)
    assert res["deleted_duplicates"] == 1
    assert res["parent_child_conflict_count"] == 1
    assert db_session.get(m.SchoolExamItem, dup_invalid.id) is None
    assert db_session.get(m.SchoolExamItem, pc_child.id) is not None


def test_english_listening_speaking_excluded_full_chain(client, student_auth, db_session):
    exam, item_excl = _make_exam_and_item(
        db_session,
        subject="english",
        label="英语·听说1",
        earned=10.0,
        max_pts=15.0,
        scope_excluded=True,
        knowledge_id="en.listening",
    )
    # 同场考试中英语笔试失分题正常可见
    item_keep = m.SchoolExamItem(
        school_exam_id=exam.id,
        question_label="英语·27",
        knowledge_id="en.reading",
        earned_points=0.0,
        max_points=2.0,
        scoring_origin="manual_entry",
        confirmed_by_user=True,
        scope_excluded=False,
        question_kind="objective",
    )
    db_session.add(item_keep)
    db_session.commit()

    # guidance.py 排除听口
    g = guidance.analyze_school_exam_errors(
        exam_meta={"id": exam.id, "subject": "english", "title": exam.title, "exam_date": "2026-11-12", "earned_points": 85.0, "max_points": 100.0, "confirmed_by_user": True},
        exam_items=[
            {"id": item_excl.id, "question_label": item_excl.question_label, "knowledge_id": item_excl.knowledge_id, "earned_points": 10.0, "max_points": 15.0, "confirmed_by_user": True, "scope_excluded": True},
            {"id": item_keep.id, "question_label": item_keep.question_label, "knowledge_id": item_keep.knowledge_id, "earned_points": 0.0, "max_points": 2.0, "confirmed_by_user": True, "scope_excluded": False},
        ],
        history_exams=[],
    )
    assert g["overview"]["confirmed_item_count"] == 1
    assert [it["question_label"] for it in g["lost_items"]] == ["英语·27"]

    resp = client.get("/api/student/school-exam-reflections", headers=student_auth)
    assert resp.status_code == 200
    labels = [it["question_label"] for it in resp.json()["items"]]
    assert "英语·27" in labels
    assert "英语·听说1" not in labels


def test_pii_redaction_fail_closed_and_asset_auth_and_batch_rollback(client, admin_auth, student_auth, db_session, monkeypatch):
    # 1. OCR 无有效检出结果时不得认定脱敏通过，且异常时禁止外发外部模型
    im = Image.new("RGB", (400, 400), color=(255, 255, 255))
    buf = BytesIO()
    im.save(buf, format="PNG")
    _, meta_blank = parser.redact_sheet_image_offline(buf.getvalue())
    assert meta_blank["safe"] is False
    assert meta_blank["reason"] == "ocr_insufficient_evidence"

    monkeypatch.setattr(parser, "_detect_upright_rotation", lambda _im: (_ for _ in ()).throw(RuntimeError("ocr down")))
    _, meta = parser.redact_sheet_image_offline(buf.getvalue())
    assert meta["safe"] is False

    # 2. 派生图权限隔离与按 batch_id 精准回滚
    exam, item = _make_exam_and_item(db_session, label="数学·22", earned=1.0, max_pts=5.0)
    item.stem_state = "vision_draft"
    key1 = files.write_blob(buf.getvalue())
    key2 = files.write_blob(buf.getvalue())
    a1 = m.SchoolExamItemAsset(school_exam_id=exam.id, school_exam_item_id=item.id, asset_kind="stem_figure", storage_key=key1, batch_id="batch-1")
    a2 = m.SchoolExamItemAsset(school_exam_id=exam.id, school_exam_item_id=item.id, asset_kind="handwriting_crop", storage_key=key2, batch_id="batch-2")
    db_session.add_all([a1, a2])
    db_session.commit()

    a1_id, a2_id = a1.id, a2.id
    # 未确认 stem_state 时 stem_figure 返回 403；handwriting_crop 放行
    r_fig = client.get(f"/api/student/school-exam-reflections/{item.id}/assets/{a1_id}", headers=student_auth)
    assert r_fig.status_code == 403
    r_hw = client.get(f"/api/student/school-exam-reflections/{item.id}/assets/{a2_id}", headers=student_auth)
    assert r_hw.status_code == 200

    # 仅回滚 batch-2，batch-1 完好
    r_rb = client.post(f"/api/school-exams/{exam.id}/assets/rollback-batch/batch-2", headers=admin_auth)
    assert r_rb.status_code == 200
    assert r_rb.json()["deleted_assets"] == 1
    db_session.expire_all()
    assert db_session.get(m.SchoolExamItemAsset, a1_id) is not None
    assert db_session.get(m.SchoolExamItemAsset, a2_id) is None


def test_answer_verification_p2_rubric_compat_and_capability_boundaries(client, student_auth, db_session, monkeypatch):
    exam, item = _make_exam_and_item(
        db_session,
        subject="math",
        label="数学·21",
        earned=2.0,
        max_pts=5.0,
        knowledge_id="math.func.quadratic",
    )
    item.answer_states = {"correct_answer_state": "missing"}
    db_session.commit()

    # 未过答案核验拦截采分点生成与正式提交
    r_rub_block = client.post(f"/api/student/school-exam-reflections/{item.id}/rubric-diagnose", headers=student_auth)
    assert r_rub_block.status_code == 409

    r_block = client.post(
        f"/api/student/school-exam-reflections/{item.id}",
        headers=student_auth,
        json={"error_category": "method", "stuck_point": "顶点公式记反了导致对称轴出错", "fix_strategy": "重做同类配方求顶点题"},
    )
    assert r_block.status_code == 409

    # 仅暂存草稿（draft）同样不允许跳步生成采分点或正式提交
    r_draft = client.put(
        f"/api/student/school-exam-reflections/{item.id}/answer-draft",
        headers=student_auth,
        json={"correct_answer_text": "y=(x-1)^2-1", "action": "save_draft"},
    )
    assert r_draft.status_code == 200
    assert client.post(f"/api/student/school-exam-reflections/{item.id}/rubric-diagnose", headers=student_auth).status_code == 409

    # 敷衍答案被拦截
    r_rej = client.put(
        f"/api/student/school-exam-reflections/{item.id}/answer-draft",
        headers=student_auth,
        json={"correct_answer_text": "不会", "action": "verify"},
    )
    assert r_rej.status_code == 200, r_rej.text
    assert r_rej.json()["answer_states"]["correct_answer_state"] == "rejected"

    # 合理等价解法通过核验（且不依赖学校得分）
    monkeypatch.setattr(ai_tutor, "_post_chat_completion", lambda *a, **kw: ('{"status": "passed", "reason": "配方正确", "basis": "二次函数顶点公式"}', "deepseek-test"))
    r_ok = client.put(
        f"/api/student/school-exam-reflections/{item.id}/answer-draft",
        headers=student_auth,
        json={"correct_answer_text": "y=(x-1)^2-1，顶点(1,-1)", "action": "verify"},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["answer_states"]["correct_answer_state"] == "verified_ai"

    # 生成 Step Rubric 并校验 P2 validate_rubric 100% 兼容
    r_rub = client.post(f"/api/student/school-exam-reflections/{item.id}/rubric-diagnose", headers=student_auth)
    assert r_rub.status_code == 200
    rub = r_rub.json()["reflection_rubric"]
    assert rub["rubric_source"] == "ai_derived_reflection"
    p2.validate_rubric({"rubric": rub["rubric"]}, item.max_points)

    # 仅生成采分点但未完成针对性纠错任务时，仍禁止正式提交复盘
    r_block_corr = client.post(
        f"/api/student/school-exam-reflections/{item.id}",
        headers=student_auth,
        json={"error_category": "method", "stuck_point": "顶点公式记反了导致对称轴出错", "fix_strategy": "重做同类配方求顶点题"},
    )
    assert r_block_corr.status_code == 409
    assert r_block_corr.json()["detail"] == "TARGETED_CORRECTION_REQUIRED"

    # 勾选完成针对性纠错任务后，正式提交复盘成功
    tasks_done = [{**t, "completed": True} for t in rub["targeted_tasks"]]
    r_done_corr = client.put(
        f"/api/student/school-exam-reflections/{item.id}/rubric-draft",
        headers=student_auth,
        json={"targeted_tasks": tasks_done, "mark_correction_completed": True},
    )
    assert r_done_corr.status_code == 200
    r_sub_ok = client.post(
        f"/api/student/school-exam-reflections/{item.id}",
        headers=student_auth,
        json={"error_category": "method", "stuck_point": "顶点公式中一次项系数符号记反导致对称轴出错", "fix_strategy": "下次先写成配方法顶点式再读出对称轴"},
    )
    assert r_sub_ok.status_code == 200
    assert r_sub_ok.json()["reflection_status"] == "completed"

    # 核查四态能力边界（math_function vs ethics_open_book vs physics practice_view_only）
    _make_exam_and_item(db_session, subject="physics", label="物理·19", earned=1.0, max_pts=4.0, knowledge_id="phy.ohm")
    r_list = client.get("/api/student/school-exam-reflections", headers=student_auth)
    assert r_list.status_code == 200
    by_lbl = {it["question_label"]: it for it in r_list.json()["items"]}
    assert by_lbl["数学·21"]["capability_boundary"]["independent_verification_supported"] is True
    assert by_lbl["物理·19"]["capability_boundary"]["independent_verification_supported"] is False
    assert by_lbl["物理·19"]["capability_boundary"]["training_entry_mode"] == "practice_view_only"


def test_incremental_backfill_blocks_wrong_exam_and_ambiguous_question(db_session):
    exam, item = _make_exam_and_item(db_session, label="数学·8", question_kind="objective")
    item.external_question_id = "Q8"
    db_session.commit()
    good = {"examName": exam.title, "examDate": str(exam.exam_date), "subjects": [
        {"subjectName": "数学", "smallQuestions": [{"id": "Q8", "questionName": "8", "titleType": 1,
         "score": item.earned_points, "fullScore": item.max_points, "questionAnswer": "A"}]}]}
    wrong = {**good, "examDate": "2026-11-13"}
    assert ib.run_incremental_backfill(db_session, exam, {"exams": [wrong]})["identity_blocked"]
    assert ib.run_incremental_backfill(db_session, exam, {"exams": [good, good]})["identity_blocked"]
    assert ib.run_incremental_backfill(db_session, exam, {**good, "examName": "无关考试"})["identity_blocked"]
    duplicate = {**good, "subjects": [{**good["subjects"][0], "smallQuestions": good["subjects"][0]["smallQuestions"] * 2}]}
    assert ib.run_incremental_backfill(db_session, exam, duplicate)["blocked_matches"] == 2
    wrong_id = {**good, "subjects": [{**good["subjects"][0], "smallQuestions": [
        {**good["subjects"][0]["smallQuestions"][0], "id": "OTHER"}]}]}
    assert ib.run_incremental_backfill(db_session, exam, wrong_id)["blocked_matches"] == 1
    db_session.refresh(item)
    assert not item.correct_answer_text
    assert ib.run_incremental_backfill(db_session, exam, {"exams": [wrong, good]})["correct_answer_filled"] == 1
    db_session.refresh(item)
    assert item.correct_answer_text == "A"
    assert ib.run_incremental_backfill(db_session, exam, good)["filled"] == 0
