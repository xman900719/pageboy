"""P3: real HTTP and independent PostgreSQL 16 transactions & concurrency."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
import os
import socket
from threading import Barrier, Thread
import time
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
import uvicorn

from shutong import models as m
from shutong import special_training as p2
from shutong.database import Base, get_db
from shutong.main import app

TEST_URL = os.environ.get("P2_TEST_DATABASE_URL")
WORKERS = 8
pytestmark = pytest.mark.skipif(not TEST_URL, reason="P3 requires isolated real PostgreSQL P2_TEST_DATABASE_URL")


@pytest.fixture
def p3_pg_engine():
    parsed = make_url(TEST_URL)
    assert parsed.drivername == "postgresql+psycopg"
    schema = "p3_" + uuid4().hex
    admin = create_engine(parsed, connect_args={"connect_timeout": 5})
    with admin.begin() as conn:
        conn.execute(text(f"CREATE SCHEMA {schema}"))
    engine = create_engine(
        parsed,
        pool_size=WORKERS,
        max_overflow=0,
        pool_timeout=30,
        connect_args={
            "connect_timeout": 5,
            "options": f"-c search_path={schema} -c statement_timeout=30000 -c lock_timeout=20000",
        },
    )
    try:
        Base.metadata.create_all(engine)
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as conn:
            conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
        admin.dispose()


@pytest.fixture
def p3_pg_server(p3_pg_engine, monkeypatch):
    s_token = "p3-test-student-" + uuid4().hex
    a_token = "p3-test-admin-" + uuid4().hex
    monkeypatch.setenv("SHUTONG_STUDENT_TOKEN", s_token)
    monkeypatch.setenv("SHUTONG_ADMIN_TOKEN", a_token)
    monkeypatch.delenv("SHUTONG_TOKEN", raising=False)

    def independent_session():
        with Session(p3_pg_engine) as db:
            yield db

    monkeypatch.setitem(app.dependency_overrides, get_db, independent_session)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
    thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + 10
        while not server.started and thread.is_alive() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert server.started
        yield (
            f"http://127.0.0.1:{listener.getsockname()[1]}",
            {"Authorization": "Bearer " + s_token},
            {"Authorization": "Bearer " + a_token},
        )
    finally:
        server.should_exit = True
        thread.join(timeout=10)
        listener.close()
        assert not thread.is_alive()


def test_p3_pg16_observation_concurrent_reads_and_stale_loop_fix(p3_pg_engine, p3_pg_server):
    url, student_headers, admin_headers = p3_pg_server
    with Session(p3_pg_engine) as db:
        goal = m.Goal(learner_id="owner", subject="math", target_points=90, max_points=100, minutes_per_day=20, version=1)
        e1 = m.SchoolExam(learner_id="owner", title="PG期中", exam_date=date(2026, 11, 10), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=70, max_points=100)
        e2 = m.SchoolExam(learner_id="owner", title="PG月考", exam_date=date(2026, 11, 20), subject="math", source_kind="manual_entry", confirmed_by_user=True, earned_points=88, max_points=100)
        db.add_all([goal, e1, e2])
        db.flush()

        it1 = m.SchoolExamItem(school_exam_id=e1.id, question_label="23", knowledge_id="math.function", earned_points=4, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        it2 = m.SchoolExamItem(school_exam_id=e2.id, question_label="24", knowledge_id="math.function", earned_points=9, max_points=10, scoring_origin="manual_entry", confirmed_by_user=True)
        db.add_all([it1, it2])
        db.flush()

        sess = m.PracticeSession(
            learner_id="owner", subject="math", purpose="training", target_count=1, status="sealed",
            p2_specialty="math_function", p2_stage="correction",
            p2_state={"source_item_id": it1.id, "goal_id": goal.id, "used_ms": 1000},
            p2_revision=1,
            created_at=datetime(2026, 11, 12, 2, 0, tzinfo=timezone.utc),
            completed_at=datetime(2026, 11, 13, 2, 0, tzinfo=timezone.utc),
        )
        db.add(sess)
        db.commit()
        it1_id, it2_id, goal_id = it1.id, it2.id, goal.id

    # 1. 并发 8 线程读取学生端观察与管理端待审核队列
    barrier = Barrier(WORKERS)

    def worker(idx: int):
        barrier.wait(timeout=10)
        with httpx.Client(base_url=url, timeout=15, trust_env=False) as c:
            if idx % 2 == 0:
                r = c.get("/api/student/growth/observations?subject=math", headers=student_headers)
                assert r.status_code == 200
                data = r.json()
                assert data["threads"][0]["latest_training_status"] == "in_progress"
                return ("student", len(data["threads"]))
            r = c.get("/api/admin/growth/comparisons", headers=admin_headers)
            assert r.status_code == 200
            data = r.json()
            assert len(data["pending_observations"]) == 1
            return ("admin", data["pending_observations"][0]["queue_reason"])

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(worker, range(WORKERS)))
    assert all(res[1] in (2, "new_pair") for res in results)

    # 2. 真实 PG16 事务下验证审核 -> 源题修改失效 -> 重审改判退出队列
    basis = {k: "PG核实" for k in ("subject", "knowledge", "question_type", "subquestion_and_skill", "scoring_rule", "max_points", "difficulty", "exam_conditions", "paper_source")}
    confirmed = {k: True for k in basis}
    with httpx.Client(base_url=url, timeout=15, trust_env=False) as c:
        r1 = c.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "goal_id": goal_id, "basis": basis, "confirmed_dimensions": confirmed, "verdict": "comparable", "reason": "PG可比"}, headers=admin_headers)
        assert r1.status_code == 200
        rev_id = r1.json()["id"]

        with Session(p3_pg_engine) as db:
            row = db.get(m.SchoolExamItem, it1_id)
            row.max_points = 12
            db.commit()

        adm = c.get("/api/admin/growth/comparisons", headers=admin_headers).json()
        assert adm["pending_observations"][0]["queue_reason"] == "stale_source_snapshot"
        assert adm["pending_observations"][0]["previous_review_id"] == rev_id

        r2 = c.post("/api/admin/growth/comparisons", json={"previous_item_id": it1_id, "later_item_id": it2_id, "basis": basis, "confirmed_dimensions": {}, "verdict": "cannot_compare", "reason": "PG改判不可比", "previous_review_id": rev_id}, headers=admin_headers)
        assert r2.status_code == 200
        adm2 = c.get("/api/admin/growth/comparisons", headers=admin_headers).json()
        assert adm2["pending_observations"] == []
        assert adm2["records"][0]["source_valid"] is True
