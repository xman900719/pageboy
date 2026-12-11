"""ST-005：使用虚构测试数据验证数学纵向闭环（目标→诊断→差距→计划→复练→未见题复测）。"""
import pytest
from sqlalchemy import func, select

from shutong import models as m
from shutong.database import get_db
from shutong.main import app


@pytest.fixture
def db(client):
    yield from app.dependency_overrides[get_db]()


@pytest.fixture
def math_pool(client, auth):
    """一个已核实来源 + 三个虚构知识点的已发布单选题池（全部虚构测试数据）。

    题量按曝光纪律反推：evaluation 只发未见题、training 按（最少曝光优先）轮换会消耗未见过的新题，
    因此每个需要 N 道“全新未见 evaluation”的阶段都要预留独立题目：
    - math.gap 9 道：诊断×3 + 复练×3（新题）+ 复测×3；
    - math.ok 8 道：仅用于提示污染反例（3 道 evaluation）；
    - math.sparse 4 道：基线×3 + 复测×1。
    （设计规格 §5 的“各 ≥8 道”允许此规模；8 道会让 math.gap 第 3 道复测 evaluation 落 404。）
    """
    src = client.post("/api/admin/sources", json={
        "title": "虚构测试数据：数学纵向闭环题源", "subject": "math",
        "rights_status": "personal_use_reviewed", "verified": True}, headers=auth).json()["id"]
    published_ids = {}
    for knowledge_id, count, label in (("math.gap", 9, "短板"), ("math.ok", 3, "对照"), ("math.sparse", 4, "稀疏")):
        ids = []
        for i in range(count):
            q = client.post("/api/admin/questions", json={
                "source_document_id": src,
                "stem": f"虚构测试数据：{label}考点 {knowledge_id} 第{i + 1}题：1+1 等于几？",
                "options": ["A. 1", "B. 2"], "correct_answer": "B",
                "knowledge_ids": [knowledge_id], "max_points": 2}, headers=auth)
            assert q.status_code == 201
            version_id = q.json()["id"]
            assert client.post(f"/api/admin/questions/{version_id}/review", headers=auth).status_code == 200
            assert client.post(f"/api/admin/questions/{version_id}/publish", headers=auth).status_code == 200
            ids.append(version_id)
        published_ids[knowledge_id] = ids
    return published_ids


def test_math_vertical_loop(client, student_auth, db, math_pool):
    exposures_created = 0
    attempts_recorded = 0

    def next_item(purpose=None):
        nonlocal exposures_created
        path = "/api/practice/next?subject=math"
        if purpose:
            path += f"&purpose={purpose}"
        r = client.get(path, headers=student_auth)
        assert r.status_code == 200, r.text
        exposures_created += 1
        return r.json()

    def submit(cid, item, answer, hints=False):
        nonlocal attempts_recorded
        r = client.post("/api/practice/attempts", json={
            "client_attempt_id": cid, "exposure_id": item["exposure_id"],
            "answer": answer, "hints_used": hints}, headers=student_auth)
        assert r.status_code == 201, r.text
        attempts_recorded += 1
        return r.json()


    goal = client.post("/api/goals", json={"subject": "math", "target_points": 90, "max_points": 100, "minutes_per_day": 15}, headers=student_auth)
    assert goal.status_code == 201


    empty_profile = client.get("/api/guidance/profile?subject=math", headers=student_auth).json()
    assert empty_profile["knowledge"] == []
    empty_plan = client.get("/api/guidance/plan?subject=math", headers=student_auth).json()
    empty_steps = {s["topic"]: s for s in empty_plan["steps"]}
    assert empty_steps["基础运算与薄弱短板"]["gap_type"] == "INSUFFICIENT_EVIDENCE"
    assert empty_steps["核心知识达标模块"]["gap_type"] == "INSUFFICIENT_EVIDENCE"
    assert "observed_rate" not in empty_steps["基础运算与薄弱短板"]
    empty_validation = client.get("/api/guidance/validation?subject=math", headers=student_auth)
    assert empty_validation.status_code == 200
    assert empty_validation.json()["verdict"] == "CANNOT_COMPARE"
    assert empty_validation.json()["knowledge"] == []


    diag_ids = []
    for i in range(3):
        item = next_item(purpose="evaluation")
        assert item["unseen_at_exposure"] is True
        assert "knowledge_ids" not in item
        result = submit(f"diag-{i}", item, "A")
        assert result["earned_points"] == 0
        assert result["evaluation_valid_unseen"] is True
        diag_ids.append(item["question_version_id"])


    plan = client.get("/api/guidance/plan?subject=math", headers=student_auth).json()
    assert plan["planning_threshold"] == 0.9
    steps = {s["topic"]: s for s in plan["steps"]}
    gap = steps["基础运算与薄弱短板"]
    assert gap["gap_type"] == "KNOWLEDGE_GAP"
    assert gap["action"] == "targeted_practice_then_unseen_evaluation"
    assert gap["observed_rate"] == 0
    assert steps["核心知识达标模块"]["gap_type"] == "INSUFFICIENT_EVIDENCE"
    assert steps["核心知识达标模块"]["priority"] == 0


    for i in range(3):
        item = next_item()
        submit(f"train-{i}", item, "B")


    retest_ids = []
    for i in range(3):
        item = next_item(purpose="evaluation")
        assert item["unseen_at_exposure"] is True
        result = submit(f"retest-{i}", item, "B")
        assert result["earned_points"] == 2
        assert result["evaluation_valid_unseen"] is True
        retest_ids.append(item["question_version_id"])
    assert set(retest_ids).isdisjoint(diag_ids)


    validation = client.get("/api/guidance/validation?subject=math", headers=student_auth)
    assert validation.status_code == 200
    report = validation.json()
    assert report["verdict"] == "IMPROVED_ON_COMPARABLE_SCOPE"
    assert report["comparable"] is True
    assert report["score_prediction"] is None
    assert report["disclaimer"]
    kids = {e["topic"]: e for e in report["knowledge"]}
    assert set(kids) == {"基础运算与薄弱短板"}
    entry = kids["基础运算与薄弱短板"]
    assert entry["verdict"] == "improved"
    assert entry["baseline_rate"] == 0 and entry["retest_rate"] == 1
    assert entry["baseline_items"] == 3 and entry["retest_items"] == 3


    for i in range(3):
        item = next_item(purpose="evaluation")
        result = submit(f"contam-{i}", item, "A", hints=True)
        assert result["evaluation_valid_unseen"] is False
    contaminated = client.get("/api/guidance/validation?subject=math", headers=student_auth).json()
    assert "核心知识达标模块" not in {e["topic"] for e in contaminated["knowledge"]}
    assert contaminated["verdict"] == "IMPROVED_ON_COMPARABLE_SCOPE"
    contaminated_profile = client.get("/api/guidance/profile?subject=math", headers=student_auth).json()
    assert "核心知识达标模块" not in {e["topic"] for e in contaminated_profile["knowledge"]}


    for i in range(3):
        item = next_item(purpose="evaluation")
        assert item["unseen_at_exposure"] is True
        assert submit(f"sparse-base-{i}", item, "B")["evaluation_valid_unseen"] is True
    item = next_item(purpose="evaluation")
    assert submit("sparse-retest-0", item, "B")["evaluation_valid_unseen"] is True
    final = client.get("/api/guidance/validation?subject=math", headers=student_auth).json()
    final_kids = {e["topic"]: e for e in final["knowledge"]}
    assert set(final_kids) == {"基础运算与薄弱短板", "拓展提升考点"}
    assert [e["topic"] for e in final["knowledge"]] == ["基础运算与薄弱短板", "拓展提升考点"]
    sparse = final_kids["拓展提升考点"]
    assert sparse["verdict"] == "cannot_compare"
    assert sparse["reason"] == "insufficient_retest"
    assert final["verdict"] == "IMPROVED_ON_COMPARABLE_SCOPE"
    assert final["comparable"] is True


    assert db.scalar(select(func.count()).select_from(m.Exposure)) == exposures_created
    assert db.scalar(select(func.count()).select_from(m.AnswerAttempt)) == attempts_recorded


    assert db.scalar(select(func.count()).select_from(m.Exposure)) == exposures_created
    assert db.scalar(select(func.count()).select_from(m.AnswerAttempt)) == attempts_recorded
