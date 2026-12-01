"""Existing authenticated API job flow over an isolated synthetic host exchange."""
import threading
import time

from shutong import k12100_backfill as backfill
from shutong import k12100_report_exchange as exchange
from shutong import school_report_pipeline as reports


def test_isolated_report_runner_keeps_local_gate_and_reuses_job_flow(client, admin_auth, student_auth, monkeypatch, tmp_path):
    root = tmp_path / "exchange"
    private = tmp_path / "host-private"
    root.mkdir(mode=0o700)
    private.mkdir(mode=0o700)
    monkeypatch.setenv("SHUTONG_ENV", "production")
    monkeypatch.setenv(exchange.ENV_NAME, str(root))
    monkeypatch.setattr(backfill, "_is_isolated_container", lambda: True)
    monkeypatch.setattr(backfill, "resolve_k12100_config_dir", lambda *a, **kw: tmp_path / "unmounted-credentials")
    monkeypatch.setattr(backfill, "parse_secure_env_file", lambda *a: (_ for _ in ()).throw(AssertionError("container read host credentials")))
    monkeypatch.setattr(backfill, "_JOBS", {})
    monkeypatch.setattr(backfill, "_JOB_ORDER", [])
    monkeypatch.setattr(backfill, "_ACTIVE_JOB_ID", None)
    monkeypatch.setattr(reports, "hydrate_incomplete_local_reports", lambda *a, **kw: {})
    monkeypatch.setattr(reports, "collect_complete_skip_targets", lambda *a, **kw: {"complete_external_exam_ids": ["synthetic-existing"], "complete_identities": []})
    prefix = "/api/school-exams/k12100-sync"
    assert client.get(prefix + "/status", headers=admin_auth).json()["can_run_report"] is False
    assert client.post(prefix + "/report-jobs", headers=admin_auth, json={}).status_code == 409
    exchange.mark_ready(root)
    status = client.get(prefix + "/status", headers=admin_auth).json()
    assert status["is_isolated"] is True
    assert status["can_run_local"] is False
    assert status["can_run_report"] is True
    assert status["report_runner_ready"] is True
    assert client.post(prefix + "/jobs", headers=admin_auth, json={}).status_code == 409
    assert client.post(prefix + "/report-jobs", headers=student_auth, json={}).status_code == 403
    seen = []
    def fake_download(_private, args):
        seen.append(args)
        return {"status": "collected", "home_exams": [{"external_exam_id": "synthetic-existing", "already_synced": True}], "downloads": [], "failures": []}, None
    stop = threading.Event()
    def runner():
        while not stop.is_set():
            if exchange.serve_once(root, private, fake_download):
                return
            time.sleep(.01)
    thread = threading.Thread(target=runner)
    thread.start()
    try:
        response = client.post(prefix + "/report-jobs", headers=admin_auth, json={"max_exams": 1, "headless": True})
        assert response.status_code == 202, response.text
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = client.get(prefix + "/jobs/" + job_id, headers=admin_auth).json()
            if job["state"] in {"completed", "failed"}:
                break
            time.sleep(.05)
        assert job["state"] == "completed", job
        assert job["report_result"]["totals"]["skipped_existing"] == 1
        assert job["report_result"]["knowledge_evidence_created"] == 0
        assert len(seen) == 1
        assert seen[0]["skip_exam_ids"] == {"synthetic-existing"}
        assert seen[0]["max_exams"] == 1
    finally:
        stop.set()
        thread.join(5)
