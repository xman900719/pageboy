"""PLAN-P3-R1.1 效果观察闭环：AST 纯度、双维度状态机、时序/目标、API 闭环与防泄题验证。"""
from __future__ import annotations

import ast
from datetime import date, datetime, timezone
import json
from pathlib import Path
import subprocess
import sys

from sqlalchemy import select
from shutong import models as m
from shutong import effect_observation as obs
from shutong.database import get_db

IMPORT_ALLOWLIST = {"__future__", "dataclasses", "collections", "typing", "datetime", "zoneinfo"}
FORBIDDEN_SOURCE_SYMBOLS = [
    "sqlalchemy",
    "fastapi",
    "httpx",
    "pydantic",
    "special_training",
    "growth_index_api",
    "open(",
    "__import__",
    "importlib",
    "import os",
    "import sys",
    "from os",
    "from sys",
]


def _db_session(client):
    gen = client.app.dependency_overrides[get_db]()
    return gen, next(gen)


def _close_gen(gen):
    try:
        next(gen)
    except StopIteration:
        pass


def test_p3_observation_ast_purity_and_zero_infrastructure():
    path = Path(obs.__file__)
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    roots = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            roots.add((node.module or "").split(".")[0])
    assert roots <= IMPORT_ALLOWLIST, f"非法顶层导入：{roots - IMPORT_ALLOWLIST}"
    for symbol in FORBIDDEN_SOURCE_SYMBOLS:
        assert symbol not in source, f"effect_observation.py 不得出现基础设施符号：{symbol}"

    api_root = path.resolve().parent.parent
    code = (
        "from shutong.effect_observation import build_observation_threads, TRAINING_STATUSES, COMPARISON_STATUSES\n"
        "assert len(TRAINING_STATUSES) == 9\n"
        "assert len(COMPARISON_STATUSES) == 4\n"
        "threads, t_counts, c_counts = build_observation_threads('math', [], [], {}, {})\n"
        "assert threads == [] and sum(t_counts.values()) == 0 and sum(c_counts.values()) == 0\n"
    )
    res = subprocess.run([sys.executable, "-c", code], cwd=api_root, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr


def test_training_status_all_nine_enums_and_branching_chains():
    lost = [
        obs.SchoolLostItemDTO("i-none", "e1", "考1", date(2026, 11, 10), "math", "1", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("i-prog", "e1", "考1", date(2026, 11, 10), "math", "2", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("i-pend", "e1", "考1", date(2026, 11, 10), "math", "3", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("i-remed", "e1", "考1", date(2026, 11, 10), "math", "4", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("i-pass", "e1", "考1", date(2026, 11, 10), "math", "5", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("i-unavail", "e1", "考1", date(2026, 11, 10), "math", "6", "math.fn", "函数", 4, 10, "manual_entry", "pending"),
    ]
    all_items = [obs.SchoolItemFactDTO(x.item_id, x.exam_id, x.exam_title, x.exam_date, x.subject, x.question_label, x.knowledge_code, x.knowledge_name, x.earned_points, x.max_points, x.scoring_origin) for x in lost]

    t0 = datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 13, 1, 0, tzinfo=timezone.utc)
    t2 = datetime(2026, 11, 14, 1, 0, tzinfo=timezone.utc)
    t3 = datetime(2026, 11, 15, 1, 0, tzinfo=timezone.utc)

    sessions = {
        "i-prog": [
            obs.TrainingSessionDTO("c1", "math_function", "correction", "sealed", None, "i-prog", "g1", True, t0, t1),
            obs.TrainingSessionDTO("v1", "math_function", "variation", "sealed", "c1", "i-prog", "g1", True, t1, t2),
        ],
        "i-pend": [
            obs.TrainingSessionDTO("tm-pend", "math_function", "timed", "sealed", None, "i-pend", "g1", True, t0, t1, assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", False, None, "0", "10", 1)),
        ],
        "i-remed": [
            # 分叉链：第一条未达标，第二条达标（但以最近链状态为准）
            obs.TrainingSessionDTO("c-r", "math_function", "correction", "sealed", None, "i-remed", "g1", True, t0, t1),
            obs.TrainingSessionDTO("tm-r1", "math_function", "timed", "sealed", "c-r", "i-remed", "g1", True, t1, t2, assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, False, "8.4", "10", 1)),
        ],
        "i-pass": [
            obs.TrainingSessionDTO("tm-pass", "math_function", "timed", "sealed", None, "i-pass", "g1", True, t0, t3, assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0)),
        ],
        "i-unavail": [
            obs.TrainingSessionDTO("tm-bad", "math_function", "timed", "sealed", None, "i-unavail", "g1", True, t0, t3, assessment_integrity="unavailable", self_check_summary=None),
        ],
    }

    threads, t_counts, _ = obs.build_observation_threads("math", lost, all_items, sessions, {})
    by_item = {t["anchor"]["item_id"]: t for t in threads}
    assert by_item["i-none"]["latest_training_status"] == "not_started"
    assert by_item["i-prog"]["latest_training_status"] == "in_progress"
    assert by_item["i-pend"]["latest_training_status"] == "self_check_pending"
    assert by_item["i-remed"]["latest_training_status"] == "needs_remediation"
    assert by_item["i-pass"]["latest_training_status"] == "passed"
    assert by_item["i-unavail"]["latest_training_status"] == "assessment_unavailable"
    assert sum(t_counts.values()) == len(threads) == 6

    # 道法 completed & data_integrity_issue
    eth_lost = [
        obs.SchoolLostItemDTO("e-ok", "ee1", "道法1", date(2026, 11, 10), "ethics", "1", "eth.k1", "国情", 2, 6, "manual_entry", "pending"),
        obs.SchoolLostItemDTO("e-bad", "ee1", "道法1", date(2026, 11, 10), "ethics", "2", "eth.k1", "国情", 2, 6, "manual_entry", "pending"),
    ]
    eth_all = [obs.SchoolItemFactDTO(x.item_id, x.exam_id, x.exam_title, x.exam_date, x.subject, x.question_label, x.knowledge_code, x.knowledge_name, x.earned_points, x.max_points, x.scoring_origin) for x in eth_lost]
    eth_sess = {
        "e-ok": [obs.TrainingSessionDTO("es-1", "ethics_open_book", "open_book", "sealed", None, "e-ok", None, False, t0, t1, ethics_four_steps_complete=True)],
        "e-bad": [obs.TrainingSessionDTO("es-2", "ethics_open_book", "open_book", "sealed", None, "e-bad", None, False, t0, t1, ethics_four_steps_complete=False)],
    }
    eth_threads, eth_counts, _ = obs.build_observation_threads("ethics", eth_lost, eth_all, eth_sess, {})
    eth_by = {t["anchor"]["item_id"]: t for t in eth_threads}
    assert eth_by["e-ok"]["latest_training_status"] == "completed"
    assert eth_by["e-bad"]["latest_training_status"] == "data_integrity_issue"
    assert sum(eth_counts.values()) == 2

    # 非专项学科 not_applicable
    phy_lost = [obs.SchoolLostItemDTO("p-1", "pe1", "物1", date(2026, 11, 10), "physics", "1", "phy.k1", "力学", 2, 6, "manual_entry", "completed")]
    phy_all = [obs.SchoolItemFactDTO("p-1", "pe1", "物1", date(2026, 11, 10), "physics", "1", "phy.k1", "力学", 2, 6, "manual_entry")]
    phy_threads, phy_counts, _ = obs.build_observation_threads("physics", phy_lost, phy_all, {}, {})
    assert phy_threads[0]["latest_training_status"] == "not_applicable"
    assert phy_counts["not_applicable"] == 1


def test_timing_beijing_abnormal_and_suggested_goal_id():
    prev = obs.SchoolLostItemDTO("prev", "e1", "考1", date(2026, 11, 10), "math", "1", "math.fn", "函数", 4, 10, "manual_entry", "pending")
    later = obs.SchoolItemFactDTO("later", "e2", "考2", date(2026, 11, 20), "math", "1", "math.fn", "函数", 9, 10, "manual_entry")

    # 1. UTC 跨午夜：2026-11-10T16:30Z -> 北京 2026-11-11（严格晚于 11-10）
    # 链1 in_window (G1)，链2 after_later_exam (G2) -> suggested_goal_id == G1
    c1 = obs.TrainingSessionDTO("c-in", "math_function", "timed", "sealed", None, "prev", "G1", True, datetime(2026, 11, 10, 16, 30, tzinfo=timezone.utc), datetime(2026, 11, 15, 2, 0, tzinfo=timezone.utc), assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0), self_check_completed_at=datetime(2026, 11, 15, 2, 0, tzinfo=timezone.utc))
    c2 = obs.TrainingSessionDTO("c-after", "math_function", "timed", "sealed", None, "prev", "G2", True, datetime(2026, 11, 21, 1, 0, tzinfo=timezone.utc), datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc), assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0), self_check_completed_at=datetime(2026, 11, 22, 1, 0, tzinfo=timezone.utc))
    pending = obs.build_admin_pending_pairs([prev], [obs.SchoolItemFactDTO(prev.item_id, prev.exam_id, prev.exam_title, prev.exam_date, prev.subject, prev.question_label, prev.knowledge_code, prev.knowledge_name, prev.earned_points, prev.max_points, prev.scoring_origin), later], {"prev": [c1, c2]}, {})
    assert len(pending) == 1
    assert pending[0]["timing_relation"] == "in_window"
    assert pending[0]["suggested_goal_id"] == "G1"
    assert {ct["chain_id"]: ct["timing_relation"] for ct in pending[0]["chain_timings"]} == {"c-in": "in_window", "c-after": "after_later_exam"}

    # 2. 两条 in_window 链目标冲突 -> suggested_goal_id is None
    c2_conflict = obs.TrainingSessionDTO("c-in2", "math_function", "timed", "sealed", None, "prev", "G2", True, datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc), datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc), assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0), self_check_completed_at=datetime(2026, 11, 16, 1, 0, tzinfo=timezone.utc))
    pending_conflict = obs.build_admin_pending_pairs([prev], [obs.SchoolItemFactDTO(prev.item_id, prev.exam_id, prev.exam_title, prev.exam_date, prev.subject, prev.question_label, prev.knowledge_code, prev.knowledge_name, prev.earned_points, prev.max_points, prev.scoring_origin), later], {"prev": [c1, c2_conflict]}, {})
    assert pending_conflict[0]["suggested_goal_id"] is None

    # 3. 异常起止时间（completed_at < created_at 或 sealed 但 completed_at=None）-> not_confirmed_in_window, suggested_goal_id=None
    c_abn = obs.TrainingSessionDTO("c-abn", "math_function", "timed", "sealed", None, "prev", "G1", True, datetime(2026, 11, 15, 1, 0, tzinfo=timezone.utc), datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc), assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0))
    c_no_end = obs.TrainingSessionDTO("c-noend", "math_function", "timed", "sealed", None, "prev", "G1", True, datetime(2026, 11, 12, 1, 0, tzinfo=timezone.utc), None, assessment_integrity="ok", self_check_summary=obs.SelfCheckSummaryDTO("训练自检", True, True, "9", "10", 0))
    pending_abn = obs.build_admin_pending_pairs([prev], [obs.SchoolItemFactDTO(prev.item_id, prev.exam_id, prev.exam_title, prev.exam_date, prev.subject, prev.question_label, prev.knowledge_code, prev.knowledge_name, prev.earned_points, prev.max_points, prev.scoring_origin), later], {"prev": [c_abn, c_no_end]}, {})
    assert pending_abn[0]["timing_relation"] == "not_confirmed_in_window"
    assert pending_abn[0]["suggested_goal_id"] is None


def test_ethics_open_book_source_validation_and_dirty_exclusion(client, admin_auth, student_auth):
    gen, db = _db_session(client)
    try:
        eth_exam = m.SchoolExam(learner_id="owner", title="道法月考1", exam_date=date(2026, 11, 10), subject="ethics", source_kind="manual_entry", confirmed_by_user=True, earned_points=30, max_points=50)
        unconf_exam = m.SchoolExam(learner_id="owner", title="未确认道法", exam_date=date(2026, 11, 11), subject="ethics", source_kind="manual_entry", confirmed_by_user=False, earned_points=30, max_points=50)
        math_exam = m.SchoolExam(learner_id="owner", title="数学月考", exam_date=date(2026, 11, 12), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=80, max_points=100)
        db.add_all([eth_exam, unconf_exam, math_exam])
        db.flush()

        valid_lost = m.SchoolExamItem(school_exam_id=eth_exam.id, question_label="1", knowledge_id="ethics.rule", earned_points=2, max_points=6, scoring_origin="manual_entry", confirmed_by_user=True, stem_state="unconfirmed")
        full_item = m.SchoolExamItem(school_exam_id=eth_exam.id, question_label="2", knowledge_id="ethics.rule", earned_points=6, max_points=6, scoring_origin="manual_entry", confirmed_by_user=True)
        unconf_item = m.SchoolExamItem(school_exam_id=unconf_exam.id, question_label="1", knowledge_id="ethics.rule", earned_points=2, max_points=6, scoring_origin="manual_entry", confirmed_by_user=True)
        math_item = m.SchoolExamItem(school_exam_id=math_exam.id, question_label="1", knowledge_id="math.fn", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([valid_lost, full_item, unconf_item, math_item])
        db.flush()

        src = m.SourceDocument(title="道法测试卷", subject="ethics", source_class="textbook", rights_status="personal_use_reviewed", verified=True)
        db.add(src)
        db.flush()
        q = m.Question(source_document_id=src.id, subject="ethics")
        db.add(q)
        db.flush()
        qv = m.QuestionVersion(
            question_id=q.id, version=1, status="published", stem="道法开卷题", kind="subjective",
            options=[], correct_answer="参考答案不可外泄", knowledge_ids=["ethics.rule"], max_points=6,
            p2_content={
                "specialty": "ethics_open_book", "pool": "training", "budget_seconds": 600,
                "reviewed": True, "index_entry_id": "eth-entry-1",
                "source_locator": {"chapter": "第三课", "printed_page": 32, "pdf_page": 36},
                "rubric": {"version": "v1", "basis": "project_training", "parts": [{"id": "p1", "max_points": "6"}], "steps": [{"id": "s1", "part_id": "p1", "max_points": "6", "requirement": "紧扣材料", "equivalent": "等价表述", "omission": "未结合材料"}]},
            },
        )
        db.add(qv)
        db.flush()
        from shutong.special_training import content_hash
        qv.p2_reviews = [{"content_hash": content_hash(qv), "scope": "content", "conclusion": "approved", "method": "human"}]
        # 插入一条历史脏关联 open_book 会话（指向数学题）
        dirty_sess = m.PracticeSession(
            learner_id="owner", subject="ethics", purpose="training", target_count=1, status="sealed",
            p2_specialty="ethics_open_book", p2_stage="open_book", p2_state={"source_item_id": math_item.id, "used_ms": 1000}, p2_revision=1,
            completed_at=datetime(2026, 11, 13, 2, 0, tzinfo=timezone.utc),
        )
        db.add(dirty_sess)
        db.commit()
        valid_id, full_id, unconf_id, math_id, qv_id = valid_lost.id, full_item.id, unconf_item.id, math_item.id, qv.id
    finally:
        _close_gen(gen)

    # 1. 合法道法失分题（stem_state=unconfirmed 仍允许）-> 201
    r_ok = client.post("/api/practice/p2/sessions", json={"specialty": "ethics_open_book", "stage": "open_book", "source_item_id": valid_id, "question_version_ids": [qv_id]}, headers=student_auth)
    assert r_ok.status_code == 201

    # 2. 不传 source_item_id -> 201 独立开卷不变
    r_indep = client.post("/api/practice/p2/sessions", json={"specialty": "ethics_open_book", "stage": "open_book", "question_version_ids": [qv_id]}, headers=student_auth)
    assert r_indep.status_code == 201

    # 3. 满分 / 未确认考试 / 跨科 / 不存在 -> 422
    for bad_id in (full_id, unconf_id, math_id, "non-existent-id"):
        r_bad = client.post("/api/practice/p2/sessions", json={"specialty": "ethics_open_book", "stage": "open_book", "source_item_id": bad_id, "question_version_ids": [qv_id]}, headers=student_auth)
        assert r_bad.status_code == 422
        assert r_bad.json()["detail"] == "P2_CONFIRMED_LOST_SCHOOL_ITEM_REQUIRED"

    # 4. P3 读取侧静默排除历史脏关联（不进 threads，也不进 standalone_ethics_sessions）
    obs_res = client.get("/api/student/growth/observations?subject=ethics", headers=student_auth)
    assert obs_res.status_code == 200
    body = obs_res.json()
    assert body["objective_validation"] is None
    assert body["knowledge_mapping_status"] == "mapping_pending"
    assert len(body["threads"]) == 1
    assert len(body["standalone_ethics_sessions"]) == 1
    assert body["standalone_ethics_sessions"][0]["session_id"] == r_indep.json()["id"]


def test_stale_review_loop_source_unavailable_and_self_check_whitelist(client, admin_auth, student_auth):
    gen, db = _db_session(client)
    try:
        g1 = m.Goal(learner_id="owner", subject="math", target_points=90, max_points=100, minutes_per_day=20, version=1)
        e1 = m.SchoolExam(learner_id="owner", title="期中考试", exam_date=date(2026, 11, 10), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=70, max_points=100)
        e2 = m.SchoolExam(learner_id="owner", title="月考二", exam_date=date(2026, 11, 20), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=88, max_points=100)
        db.add_all([g1, e1, e2])
        db.flush()

        it1 = m.SchoolExamItem(school_exam_id=e1.id, question_label="23", knowledge_id="math.function", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True, error_note="SECRET_ERROR_NOTE_DO_NOT_LEAK")
        it2 = m.SchoolExamItem(school_exam_id=e2.id, question_label="24", knowledge_id="math.function", earned_points=9, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([it1, it2])
        db.flush()

        # 构造一条已封卷且自检未达标的 math timed 会话，验证白名单与防泄题
        src = m.SourceDocument(title="数学保留卷", subject="math", source_class="textbook", rights_status="personal_use_reviewed", verified=True)
        db.add(src)
        db.flush()
        q = m.Question(source_document_id=src.id, subject="math")
        db.add(q)
        db.flush()
        qv = m.QuestionVersion(
            question_id=q.id, version=1, status="published", stem="保留题题干", kind="subjective",
            options=[], correct_answer="SECRET_REF_ANSWER", knowledge_ids=["math.function"], max_points=10,
            p2_content={
                "specialty": "math_function", "pool": "reserved", "budget_seconds": 1800, "reviewed": True,
                "rubric": {
                    "version": "v1", "basis": "project_training",
                    "parts": [{"id": "p1", "max_points": "10"}],
                    "steps": [{"id": "s1", "part_id": "p1", "max_points": "10", "requirement": "SECRET_RUBRIC_REQ", "equivalent": "SECRET_EQUIV", "omission": "SECRET_RUBRIC_OMIT"}],
                },
            },
        )
        db.add(qv)
        db.flush()
        from shutong.special_training import content_hash
        qv.p2_reviews = [{"content_hash": content_hash(qv), "scope": "content", "conclusion": "approved", "method": "human"}]
        exp = m.Exposure(learner_id="owner", question_id=q.id, question_version_id=qv.id, purpose="training", is_unseen_at_exposure=True)
        db.add(exp)
        db.flush()
        sess = m.PracticeSession(
            learner_id="owner", subject="math", purpose="training", target_count=1, status="sealed",
            p2_specialty="math_function", p2_stage="timed", p2_state={"source_item_id": it1.id, "goal_id": g1.id, "used_ms": 600000}, p2_revision=1,
            created_at=datetime(2026, 11, 12, 2, 0, tzinfo=timezone.utc),
            completed_at=datetime(2026, 11, 14, 2, 0, tzinfo=timezone.utc),
        )
        db.add(sess)
        db.flush()
        psi = m.PracticeSessionItem(session_id=sess.id, seq=1, question_id=q.id, question_version_id=qv.id, exposure_id=exp.id, selection_reason="P2 timed", target_knowledge_codes=[], p2_budget_seconds=1800, p2_draft={"answer": "SECRET_DRAFT_TEXT"})
        att = m.AnswerAttempt(learner_id="owner", client_attempt_id="att-1", exposure_id=exp.id, question_version_id=qv.id, answer="SECRET_DRAFT_TEXT", max_points=10, scoring_origin="student_self_check")
        db.add_all([psi, att])
        db.flush()
        from shutong.special_training import content_hash
        sa = m.SelfAssessment(attempt_id=att.id, learner_id="owner", self_earned_points=8, max_points=10, p2_step_scores={"s1": "8"}, p2_rubric_hash=content_hash(qv))
        db.add(sa)
        db.commit()
        it1_id, it2_id, e1_id, g1_id = it1.id, it2.id, e1.id, g1.id
    finally:
        _close_gen(gen)

    # 1. 验证 P3 自检摘要 6 字段白名单与严禁泄题
    obs_res = client.get("/api/student/growth/observations?subject=math", headers=student_auth)
    assert obs_res.status_code == 200
    raw_text = json.dumps(obs_res.json(), ensure_ascii=False)
    for secret in ("SECRET_RUBRIC_REQ", "SECRET_RUBRIC_OMIT", "SECRET_REF_ANSWER", "SECRET_DRAFT_TEXT", "SECRET_ERROR_NOTE_DO_NOT_LEAK", "missing_steps"):
        assert secret not in raw_text
    chain = obs_res.json()["threads"][0]["training_chains"][0]
    assert set(chain["self_check_summary"].keys()) == {"scoring_origin", "complete", "passed", "earned", "max_points", "missing_step_count"}
    assert chain["self_check_summary"]["missing_step_count"] == 1
    assert chain["training_status"] == "needs_remediation"

    # 2. 管理员先审核为 comparable
    basis = {k: "已核实一致" for k in ("subject", "knowledge", "question_type", "subquestion_and_skill", "scoring_rule", "max_points", "difficulty", "exam_conditions", "paper_source")}
    confirmed = {k: True for k in basis}
    r_cmp = client.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "goal_id": g1_id, "basis": basis, "confirmed_dimensions": confirmed, "verdict": "comparable", "reason": "初审可比"}, headers=admin_auth)
    assert r_cmp.status_code == 200
    rev1_id = r_cmp.json()["id"]

    # 3. 修改源题 max_points 与 knowledge_id（使其不再满足新配对过滤条件），触发 source_valid=False
    gen2, db2 = _db_session(client)
    try:
        row_it1 = db2.get(m.SchoolExamItem, it1_id)
        row_it1.max_points = 12
        row_it1.knowledge_id = "math.geometry"
        db2.commit()
    finally:
        _close_gen(gen2)

    # 4. 已审核失效配对仍必须进入 pending_observations（不受 max_points/同知识点过滤限制）
    adm = client.get("/api/admin/growth/comparisons", headers=admin_auth)
    assert adm.status_code == 200
    pending = adm.json()["pending_observations"]
    assert len(pending) == 1
    assert pending[0]["queue_reason"] == "stale_source_snapshot"
    assert pending[0]["previous_review_id"] == rev1_id

    # 5. 携带 previous_review_id 改判 cannot_compare，应采录最新快照并干净退出重审队列
    r_revise = client.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "basis": basis, "confirmed_dimensions": {}, "verdict": "cannot_compare", "reason": "满分已变更，不可比", "previous_review_id": rev1_id}, headers=admin_auth)
    assert r_revise.status_code == 200
    adm2 = client.get("/api/admin/growth/comparisons", headers=admin_auth)
    assert adm2.json()["pending_observations"] == []
    assert adm2.json()["records"][0]["source_valid"] is True

    # 6. 再将前次考试日期改为晚于后次考试日期，使历史审核失效且 _facts(..., strict=False) 不可核验 -> source_unavailable 并退出队列
    gen3, db3 = _db_session(client)
    try:
        row_e1 = db3.get(m.SchoolExam, e1_id)
        row_e1.exam_date = date(2026, 11, 25)
        db3.commit()
    finally:
        _close_gen(gen3)

    adm3 = client.get("/api/admin/growth/comparisons", headers=admin_auth)
    assert adm3.json()["pending_observations"] == []
    obs_after = client.get("/api/student/growth/observations?subject=math", headers=student_auth).json()
    t_it1 = next(t for t in obs_after["threads"] if t["anchor"]["item_id"] == it1_id)
    assert t_it1["later_comparisons"][0]["comparison_status"] == "source_unavailable"


def test_d1_1_comparable_must_rely_on_list_verified_progress(client, admin_auth, student_auth):
    """D1-1 复现：九维未全确认/或目标不属于本学科导致 list_verified_progress() 拒绝时，P3 禁止判为 verified_comparable。"""
    gen, db = _db_session(client)
    try:
        eng_goal = m.Goal(learner_id="owner", subject="english", target_points=90, max_points=100, minutes_per_day=20, version=1)
        e1 = m.SchoolExam(learner_id="owner", title="D1数学1", exam_date=date(2026, 11, 10), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=70, max_points=100)
        e2 = m.SchoolExam(learner_id="owner", title="D1数学2", exam_date=date(2026, 11, 20), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=88, max_points=100)
        db.add_all([eng_goal, e1, e2])
        db.flush()
        it1 = m.SchoolExamItem(school_exam_id=e1.id, question_label="1", knowledge_id="math.function", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        it2 = m.SchoolExamItem(school_exam_id=e2.id, question_label="1", knowledge_id="math.function", earned_points=9, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([it1, it2])
        db.flush()
        from shutong.growth_index_api import BASIS_KEYS, _facts, list_verified_progress
        facts = _facts(db, "owner", it1.id, it2.id, True)
        # 构造一条直接入库但九维未确认且 goal_id 跨学科的脏 comparable 记录
        bad_basis = {k: {"evidence": "未核实", "confirmed": False} for k in BASIS_KEYS}
        bad_basis["_review"] = {"reason": "绕过接口写入"}
        cmp_row = m.SchoolItemComparison(
            learner_id="owner", goal_id=eng_goal.id,
            previous_item_id=it1.id, later_item_id=it2.id,
            basis=bad_basis, verdict="comparable", source_snapshot=facts, reviewed_by="owner",
        )
        db.add(cmp_row)
        db.commit()
        assert list_verified_progress(db, "owner", "math") == []
    finally:
        _close_gen(gen)

    obs_res = client.get("/api/student/growth/observations?subject=math", headers=student_auth).json()
    assert obs_res["threads"][0]["later_comparisons"][0]["comparison_status"] != "verified_comparable"


def test_d1_2_unconfirmed_item_consistent_between_student_and_admin_with_revoke(client, admin_auth, student_auth):
    """D1-2 复现：校考题取消确认后，学生端不得显示待审而管理端无待审事项；P1 撤销能力仍保留。"""
    gen, db = _db_session(client)
    try:
        e1 = m.SchoolExam(learner_id="owner", title="D2考1", exam_date=date(2026, 11, 10), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=70, max_points=100)
        e2 = m.SchoolExam(learner_id="owner", title="D2考2", exam_date=date(2026, 11, 20), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=88, max_points=100)
        db.add_all([e1, e2])
        db.flush()
        it1 = m.SchoolExamItem(school_exam_id=e1.id, question_label="1", knowledge_id="math.function", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        it2 = m.SchoolExamItem(school_exam_id=e2.id, question_label="1", knowledge_id="math.function", earned_points=9, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([it1, it2])
        db.commit()
        it1_id, it2_id = it1.id, it2.id
    finally:
        _close_gen(gen)

    basis = {k: "已核实一致" for k in ("subject", "knowledge", "question_type", "subquestion_and_skill", "scoring_rule", "max_points", "difficulty", "exam_conditions", "paper_source")}
    confirmed = {k: True for k in basis}
    r_cmp = client.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "basis": basis, "confirmed_dimensions": confirmed, "verdict": "comparable", "reason": "初审可比"}, headers=admin_auth)
    assert r_cmp.status_code == 200
    rev_id = r_cmp.json()["id"]

    # 取消后次校考题目确认
    gen2, db2 = _db_session(client)
    try:
        row_it2 = db2.get(m.SchoolExamItem, it2_id)
        row_it2.confirmed_by_user = False
        db2.commit()
    finally:
        _close_gen(gen2)

    adm = client.get("/api/admin/growth/comparisons", headers=admin_auth).json()
    obs_res = client.get("/api/student/growth/observations?subject=math", headers=student_auth).json()
    assert adm["pending_observations"] == []
    assert obs_res["threads"][0]["later_comparisons"][0]["comparison_status"] == "source_unavailable"

    # 保留 P1 撤销审核能力
    r_revoke = client.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "basis": basis, "confirmed_dimensions": {}, "verdict": "cannot_compare", "reason": "取消确认后撤销", "previous_review_id": rev_id}, headers=admin_auth)
    assert r_revoke.status_code == 200


def test_d1_3_self_assessment_created_at_after_later_exam_not_in_window(client, admin_auth, student_auth):
    """D1-3 复现：封卷时间在后次校考前，但 SelfAssessment.created_at 在后次校考后，禁止认定为 in_window。"""
    gen, db = _db_session(client)
    try:
        g1 = m.Goal(learner_id="owner", subject="math", target_points=90, max_points=100, minutes_per_day=20, version=1)
        e1 = m.SchoolExam(learner_id="owner", title="D3考1", exam_date=date(2026, 11, 10), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=70, max_points=100)
        e2 = m.SchoolExam(learner_id="owner", title="D3考2", exam_date=date(2026, 11, 20), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=95, max_points=100)
        db.add_all([g1, e1, e2])
        db.flush()
        it1 = m.SchoolExamItem(school_exam_id=e1.id, question_label="1", knowledge_id="math.function", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        it2 = m.SchoolExamItem(school_exam_id=e2.id, question_label="1", knowledge_id="math.function", earned_points=10, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([it1, it2])
        db.flush()

        src = m.SourceDocument(title="D3测试卷", subject="math", source_class="textbook", rights_status="personal_use_reviewed", verified=True)
        db.add(src)
        db.flush()
        q = m.Question(source_document_id=src.id, subject="math")
        db.add(q)
        db.flush()
        qv = m.QuestionVersion(
            question_id=q.id, version=1, status="published", stem="D3保留题", kind="subjective",
            options=[], correct_answer="参考", knowledge_ids=["math.function"], max_points=10,
            p2_content={"specialty": "math_function", "pool": "reserved", "budget_seconds": 1800, "reviewed": True, "rubric": {"version": "v1", "basis": "project_training", "parts": [{"id": "p1", "max_points": "10"}], "steps": [{"id": "s1", "part_id": "p1", "max_points": "10", "requirement": "推导", "equivalent": "等价", "omission": "遗漏"}]}},
        )
        db.add(qv)
        db.flush()
        from shutong.special_training import content_hash
        qv.p2_reviews = [{"content_hash": content_hash(qv), "scope": "content", "conclusion": "approved", "method": "human"}]
        exp = m.Exposure(learner_id="owner", question_id=q.id, question_version_id=qv.id, purpose="training", is_unseen_at_exposure=True)
        db.add(exp)
        db.flush()
        # 封卷时间 11-14（早于后考 11-20），但自检提交时间 11-22（晚于后考 11-20）
        sess = m.PracticeSession(
            learner_id="owner", subject="math", purpose="training", target_count=1, status="sealed",
            p2_specialty="math_function", p2_stage="timed", p2_state={"source_item_id": it1.id, "goal_id": g1.id, "used_ms": 600000}, p2_revision=1,
            created_at=datetime(2026, 11, 12, 2, 0, tzinfo=timezone.utc),
            completed_at=datetime(2026, 11, 14, 2, 0, tzinfo=timezone.utc),
        )
        db.add(sess)
        db.flush()
        psi = m.PracticeSessionItem(session_id=sess.id, seq=1, question_id=q.id, question_version_id=qv.id, exposure_id=exp.id, selection_reason="P2 timed", target_knowledge_codes=[], p2_budget_seconds=1800, p2_draft={"answer": "作答"})
        att = m.AnswerAttempt(learner_id="owner", client_attempt_id="att-d3", exposure_id=exp.id, question_version_id=qv.id, answer="作答", max_points=10, scoring_origin="student_self_check")
        db.add_all([psi, att])
        db.flush()
        sa = m.SelfAssessment(
            attempt_id=att.id, learner_id="owner", self_earned_points=9, max_points=10,
            p2_step_scores={"s1": "9"}, p2_rubric_hash=content_hash(qv),
            created_at=datetime(2026, 11, 22, 2, 0, tzinfo=timezone.utc),
        )
        db.add(sa)
        db.commit()
    finally:
        _close_gen(gen)

    obs_res = client.get("/api/student/growth/observations?subject=math", headers=student_auth).json()
    comp = obs_res["threads"][0]["later_comparisons"][0]
    assert comp["timing_relation"] != "in_window"
    assert comp["chain_timings"][0]["timing_relation"] != "in_window"
    adm = client.get("/api/admin/growth/comparisons", headers=admin_auth).json()
    assert adm["pending_observations"][0]["suggested_goal_id"] is None


def test_d1_4_no_duplicate_build_student_validation():
    """D1-4 复现：learning_api.py 中 build_student_validation() 不得存在重复定义。"""
    from shutong import learning_api
    tree = ast.parse(Path(learning_api.__file__).read_text(encoding="utf-8"))
    defs = [node.lineno for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "build_student_validation"]
    assert len(defs) == 1, f"build_student_validation 重复定义于行：{defs}"
