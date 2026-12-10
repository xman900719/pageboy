from __future__ import annotations

import hashlib
from pathlib import Path
import tempfile
import threading
import time
import unittest

from shutong import k12100_report_exchange as exchange


TARGET = {"exam_name": "虚构测试考试", "exam_date": "2026-10-10", "external_exam_id": "E-test"}


def packet():
    return {"status": "collected", "cookie": "NOT-TRANSFERRED", "exams": [{
        "examName": TARGET["exam_name"], "examDate": TARGET["exam_date"], "examId": "E-test",
        "studentName": "SYNTHETIC-PRIVATE", "subjects": [{"subjectName": "数学", "imgUrlList": ["https://example.invalid/private"],
            "smallQuestions": [{"id": "Q1", "questionName": "1", "score": 0, "fullScore": 2,
                "titleType": 1, "answer": "B", "questionAnswer": "A", "token": "NOT-TRANSFERRED"}],
            "cardPages": [{"imageUrl": "https://example.invalid/private", "questionVOS": [{"questionId": "Q1",
                "questionName": "1", "pagePaintingVOS": [{"page": 1, "x": 100, "y": 200, "w": 200, "h": 60}]}]}]}]}]}


class ReflectionExchangeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.root = self.base / "exchange"
        self.private = self.base / "private"
        self.root.mkdir(mode=0o700)
        self.private.mkdir(mode=0o700)
        exchange.mark_ready(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def worker(self, report, reflection=None):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if exchange.serve_once(self.root, self.private, report, reflection_collector=reflection):
                return
            time.sleep(0.02)

    def roundtrip(self, bundle, error=None, enabled=True):
        def no_report(*args):
            self.fail("report download called during reflection")

        def reflection(target):
            self.assertEqual(target, TARGET)
            return bundle, error

        t = threading.Thread(target=self.worker, args=(no_report, reflection if enabled else None))
        t.start()
        try:
            return exchange.collect_reflection(self.root, **TARGET, wait_seconds=3)
        finally:
            t.join(5)
            self.assertFalse(t.is_alive())
            self.assertEqual(list(self.root.iterdir()), [])

    def test_roundtrip_minimal_fields_and_no_report_download(self):
        result, error = self.roundtrip(packet())
        self.assertIsNone(error)
        self.assertEqual(result, exchange._reflection_packet(packet(), TARGET))
        subject = result["exams"][0]["subjects"][0]
        self.assertEqual(subject["smallQuestions"][0]["questionAnswer"], "A")
        self.assertEqual(subject["cardPages"][0]["questionVOS"][0]["pagePaintingVOS"][0]["x"], 100)
        for unwanted in ("SYNTHETIC-PRIVATE", "NOT-TRANSFERRED", "example.invalid"):
            self.assertNotIn(unwanted, str(result))

    def test_wrong_date_rejected(self):
        source = packet()
        source["exams"][0]["examDate"] = "2026-10-11"
        self.assertEqual(self.roundtrip(source), (None, "K12100_REPORT_EXCHANGE_INVALID"))

    def test_wrong_id_duplicate_or_missing_identity_rejected(self):
        for field, value in (("examId", "E-other"), ("examDate", None)):
            source = packet()
            source["exams"][0][field] = value
            with self.assertRaises(ValueError):
                exchange._reflection_packet(source, TARGET)
        source = packet()
        source["exams"] *= 2
        with self.assertRaises(ValueError):
            exchange._reflection_packet(source, TARGET)

    def test_expired_or_extra_request_fields_rejected(self):
        value = {"version": exchange.VERSION, "time": time.time(), "kind": "reflection", **TARGET}
        self.assertEqual(exchange._reflection_args(value), TARGET)
        with self.assertRaises(ValueError):
            exchange._reflection_args({**value, "path": "/not-allowed"})
        with self.assertRaises(ValueError):
            exchange._reflection_args({**value, "time": time.time() - 60})

    def test_partial_error_not_published(self):
        self.assertEqual(self.roundtrip(packet(), "K12100_CIRCUIT_BREAKER"), (None, "K12100_CIRCUIT_BREAKER"))

    def test_disabled_worker_fails_closed(self):
        self.assertEqual(self.roundtrip(packet(), enabled=False), (None, "K12100_REPORT_EXCHANGE_INVALID"))

    def test_oversize_invalid_scalar_or_duplicate_subject_rejected(self):
        for field in ({"answer": "A" * 16385}, {"answer": {"token": "x"}}, {"score": float("nan")}):
            source = packet()
            source["exams"][0]["subjects"][0]["smallQuestions"][0].update(field)
            with self.assertRaises(ValueError):
                exchange._reflection_packet(source, TARGET)
        source = packet()
        source["exams"][0]["subjects"] *= 2
        with self.assertRaises(ValueError):
            exchange._reflection_packet(source, TARGET)

    def test_legacy_report_roundtrip(self):
        data = b"%PDF-1.7\nsynthetic"
        dest = self.base / "download"
        dest.mkdir()

        def report(private, args):
            self.assertEqual(args["max_exams"], 1)
            source = private / "source.pdf"
            source.write_bytes(data)
            return {"status": "collected", "downloads": [{"file": str(source), "byte_size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(), "exam_name": "fake"}], "home_exams": [], "failures": []}, None

        t = threading.Thread(target=self.worker, args=(report,))
        t.start()
        try:
            bundle, error = exchange.collect(self.root, dest, skip_exam_ids=set(), skip_identities=[], max_exams=1, wait_seconds=3)
            self.assertIsNone(error)
            self.assertEqual(Path(bundle["downloads"][0]["file"]).read_bytes(), data)
        finally:
            t.join(5)
            self.assertFalse(t.is_alive())
        self.assertEqual(list(self.root.iterdir()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
