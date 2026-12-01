"""Synthetic transport tests. No external site, browser, DB, or real report data."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest

from shutong import k12100_report_exchange as exchange


class ReportExchangeTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.root, self.private, self.dest = [self.base / name for name in ("exchange", "private", "dest")]
        for path in (self.root, self.private, self.dest):
            path.mkdir(mode=0o700)
        self.pdf = b"%PDF-1.4\nSYNTHETIC TRANSPORT TEST - NOT A REAL REPORT\n"
        self.key = "a" * 32

    def request(self, **changes):
        value = {"version": exchange.VERSION, "time": time.time(), "max_exams": 1,
                 "skip_exam_ids": ["old"], "skip_identities": [], "exam_keyword": "虚构考试",
                 "exam_date": "2026-11", "external_exam_id": "fake"}
        value.update(changes)
        return value

    def fake_download(self, private, args):
        self.assertEqual(args["max_exams"], 1)
        self.assertEqual(args["skip_exam_ids"], {"old"})
        self.assertEqual(args["exam_keyword"], "虚构考试")
        self.assertEqual(args["exam_date"], "2026-11")
        self.assertEqual(args["external_exam_id"], "fake")
        path = private / "synthetic.pdf"
        path.write_bytes(self.pdf)
        return {"status": "collected", "home_exams": [{"external_exam_id": "fake", "exam_name": "虚构考试", "password": "never-copy"}],
                "downloads": [{"file": str(path), "sha256": hashlib.sha256(self.pdf).hexdigest(), "byte_size": len(self.pdf),
                               "external_exam_id": "fake", "exam_date": "2026-11-01", "suggested_filename": "synthetic.pdf"}],
                "failures": []}, None

    def round_trip(self, downloader):
        errors = []
        def worker():
            try:
                end = time.monotonic() + 3
                while time.monotonic() < end:
                    if exchange.serve_once(self.root, self.private, downloader):
                        return
                    time.sleep(0.01)
                errors.append("no request")
            except Exception as exc:
                errors.append(exc)
        exchange.mark_ready(self.root)
        thread = threading.Thread(target=worker)
        thread.start()
        try:
            result = exchange.collect(self.root, self.dest, skip_exam_ids={"old"}, skip_identities=[],
                                      max_exams=1, exam_keyword="虚构考试", exam_date="2026-11", external_exam_id="fake", wait_seconds=4)
        finally:
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(errors, [])
        return result

    def test_round_trip_pdf_and_metadata(self):
        bundle, error = self.round_trip(self.fake_download)
        self.assertIsNone(error)
        self.assertEqual(Path(bundle["downloads"][0]["file"]).read_bytes(), self.pdf)
        self.assertEqual(bundle["downloads"][0]["exam_date"], "2026-11-01")
        self.assertNotIn("password", json.dumps(bundle))
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(list(self.private.iterdir()))

    def test_partial_result_preserves_pdf_and_circuit_breaker(self):
        def partial(private, args):
            bundle, _ = self.fake_download(private, args)
            return bundle, "K12100_CIRCUIT_BREAKER"
        bundle, error = self.round_trip(partial)
        self.assertEqual(error, "K12100_CIRCUIT_BREAKER")
        self.assertEqual(len(bundle["downloads"]), 1)

    def test_login_failure_without_pdf(self):
        self.assertEqual(self.round_trip(lambda *_: (None, "K12100_LOGIN_REQUIRED")), (None, "K12100_LOGIN_REQUIRED"))

    def test_bad_source_hash_is_rejected(self):
        def corrupt(private, args):
            bundle, _ = self.fake_download(private, args)
            bundle["downloads"][0]["sha256"] = "0" * 64
            return bundle, None
        self.assertEqual(self.round_trip(corrupt), (None, "K12100_REPORT_EXCHANGE_INVALID"))

    def test_expired_and_extra_path_requests_fail_closed(self):
        for changes in ({"time": time.time() - 60}, {"output": "/etc/passwd"}, {"max_exams": 4}):
            exchange._write_json(self.root / f"request-{self.key}.json", self.request(**changes))
            self.assertTrue(exchange.serve_once(self.root, self.private, lambda *_: self.fail("invalid request executed")))
            path = self.root / f"result-{self.key}.json"
            self.assertEqual(exchange._read_json(path)["error"], "K12100_REPORT_EXCHANGE_INVALID")
            path.unlink()

    def test_symlink_request_cannot_read_outside_exchange(self):
        outside = self.base / "outside.json"
        outside.write_text(json.dumps(self.request()))
        (self.root / f"request-{self.key}.json").symlink_to(outside)
        self.assertTrue(exchange.serve_once(self.root, self.private, lambda *_: self.fail("symlink executed")))
        self.assertEqual(exchange._read_json(self.root / f"result-{self.key}.json")["error"], "K12100_REPORT_EXCHANGE_INVALID")
        self.assertTrue(outside.is_file())

    def test_symlink_pdf_rejected(self):
        outside = self.base / "outside.pdf"
        outside.write_bytes(self.pdf)
        def bad(private, args):
            bundle, _ = self.fake_download(private, args)
            path = private / "link.pdf"
            path.symlink_to(outside)
            bundle["downloads"][0]["file"] = str(path)
            return bundle, None
        self.assertEqual(self.round_trip(bad), (None, "K12100_REPORT_EXCHANGE_INVALID"))

    def test_stale_heartbeat_and_timeout(self):
        self.assertFalse(exchange.ready(self.root))
        exchange._write_json(self.root / "heartbeat.json", {"version": exchange.VERSION, "time": time.time() - 20})
        self.assertFalse(exchange.ready(self.root))
        with self.assertRaisesRegex(RuntimeError, "K12100_LOCAL_RUNNER_UNAVAILABLE"):
            exchange.collect(self.root, self.dest, skip_exam_ids=set(), skip_identities=[], max_exams=1)
        exchange.mark_ready(self.root)
        with self.assertRaisesRegex(RuntimeError, "K12100_BROWSER_FAILED"):
            exchange.collect(self.root, self.dest, skip_exam_ids=set(), skip_identities=[], max_exams=1, wait_seconds=.1)
        self.assertFalse(list(self.root.glob("request-*")))

    def test_exchange_permissions(self):
        exchange.mark_ready(self.root)
        self.root.chmod(0o755)
        self.assertFalse(exchange.ready(self.root))
        self.root.chmod(0o700)
        self.assertTrue(exchange.ready(self.root))


if __name__ == "__main__":
    unittest.main()
