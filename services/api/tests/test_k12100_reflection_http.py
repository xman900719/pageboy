from datetime import date
import threading
import time
from shutong import models as m
from shutong import k12100_backfill as backfill
from shutong import k12100_report_exchange as exchange
from shutong.database import get_db
from shutong.main import app


def test_reflection_http_private_exchange_to_student(client, admin_auth, student_auth, tmp_path, monkeypatch):
    gen = app.dependency_overrides[get_db]()
    db = next(gen)
    exam_id = "synthetic-reflection-http"
    objective_id = "synthetic-reflection-objective"
    subjective_id = "synthetic-reflection-subjective"
    excluded_id = "synthetic-reflection-excluded"
    try:
        db.add(m.SchoolExam(id=exam_id, learner_id="owner", subject="all", exam_date=date(2026, 10, 10),
                            title="虚构测试校考全名", external_exam_id="SYNTHETIC-E1", earned_points=1,
                            max_points=8, confirmed_by_user=True))
        for iid, label, score, maximum, kind, excluded, kid in (
            (objective_id, "数学·1", 0, 2, "objective", False, "math.arithmetic"),
            (subjective_id, "数学·2", 1, 4, "subjective", False, "math.func.quadratic"),
            (excluded_id, "英语·3", 0, 2, "objective", True, "english.synthetic"),
        ):
            db.add(m.SchoolExamItem(id=iid, school_exam_id=exam_id, question_label=label, knowledge_id=kid,
                                    earned_points=score, max_points=maximum, scoring_origin="manual_entry",
                                    confirmed_by_user=True, scope_excluded=excluded, question_kind=kind,
                                    stem_text="虚构测试题干", stem_state="confirmed", stem_source="owner_edited"))
        db.commit()
    finally:
        gen.close()
    root, private = tmp_path / "exchange", tmp_path / "runner-private"
    root.mkdir(mode=0o700); private.mkdir(mode=0o700)
    monkeypatch.setenv(exchange.ENV_NAME, str(root))
    monkeypatch.setattr(backfill, "resolve_k12100_config_dir", lambda: private)
    monkeypatch.setattr(backfill, "get_k12100_runtime_status", lambda *_: {"report_runner_ready": exchange.ready(root), "can_run_local": False})
    original_collect = exchange.collect_reflection
    monkeypatch.setattr(exchange, "collect_reflection", lambda root, **kw: original_collect(root, **kw, wait_seconds=8))
    packet = {"status": "collected", "exams": [{"examName": "月考", "examDate": "2026-10-10", "subjects": [
        {"subjectName": "数学", "examId": "SYNTHETIC-E1", "smallQuestions": [
            {"id": "S-Q1", "questionName": "1", "titleType": 1, "score": 0, "fullScore": 2, "answer": "B", "questionAnswer": "A"},
            {"id": "S-Q2", "questionName": "2", "titleType": 2, "score": 1, "fullScore": 4},
        ]}, {"subjectName": "英语", "examId": "SYNTHETIC-E1", "smallQuestions": [
            {"id": "S-Q3", "questionName": "3", "titleType": 1, "score": 0, "fullScore": 2, "answer": "D", "questionAnswer": "C"},
        ]},
    ]}]}
    calls = []
    def collect(target):
        calls.append(target.copy())
        return packet, None
    def forbidden_report(*args):
        raise AssertionError("reflection requested a report download")
    endpoint = f"/api/school-exams/{exam_id}/reflection-sync"
    assert client.post(endpoint, headers=student_auth).status_code in (401, 403)
    assert client.post(endpoint, headers=admin_auth).status_code == 409
    def run():
        exchange.mark_ready(root)
        stop = threading.Event()
        def serve():
            while not stop.is_set():
                exchange.serve_once(root, private, forbidden_report, reflection_collector=collect)
                stop.wait(.02)
        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            res = client.post(endpoint, headers=admin_auth)
            assert res.status_code == 202, res.text
            job_id = res.json()["job_id"]
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                result = client.get(f"/api/school-exams/k12100-sync/jobs/{job_id}", headers=admin_auth)
                assert result.status_code == 200, result.text
                job = result.json()
                if job["state"] in ("completed", "failed"):
                    assert job["state"] == "completed", job
                    assert job["kind"] == "reflection" and job["reflection_result"]["exam_id"] == exam_id
                    return job["reflection_result"]
                time.sleep(.05)
            raise AssertionError("reflection job not terminal")
        finally:
            stop.set(); worker.join(3)
            assert not worker.is_alive()
    first = run()
    assert first["correct_answer_filled"] >= 1
    assert first["materials"].get("status") != "failed", first
    assert any(x["item_id"] == subjective_id and x["reason"] == "correct_answer_review_required" for x in first["materials"]["pending"])
    second = run()
    assert second["filled"] == 0 and second["conflicts_added"] == 0
    assert len(calls) == 2 and all(c["external_exam_id"] == "SYNTHETIC-E1" for c in calls)
    detail = client.get(f"/api/school-exams/{exam_id}", headers=admin_auth).json()
    rows = {r["id"]: r for r in detail["items"]}
    assert (rows[objective_id]["earned_points"], rows[objective_id]["max_points"], rows[objective_id]["student_answer_text"], rows[objective_id]["correct_answer_text"]) == (0, 2, "B", "A")
    assert rows[subjective_id]["correct_answer_text"] is None and rows[subjective_id]["earned_points"] == 1
    assert rows[excluded_id]["scope_excluded"] is True
    res = client.get("/api/student/school-exam-reflections", headers=student_auth)
    assert res.status_code == 200, res.text
    visible = {r["item_id"]: r for r in res.json()["items"]}
    assert excluded_id not in visible
    assert visible[objective_id]["stem_excerpt"] == "虚构测试题干"
    assert (visible[objective_id]["student_answer_excerpt"], visible[objective_id]["correct_answer_excerpt"]) == ("B", "A")
    assert visible[subjective_id]["correct_answer_excerpt"] is None
    assert not any(p.name.startswith(("request-", "claim-", "result-")) for p in root.iterdir())
