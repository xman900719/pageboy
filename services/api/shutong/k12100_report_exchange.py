"""Private, local-only handoff of report requests and PDF results. No credentials.

The host and API mount the same 0700 directory under different absolute paths.
Only fixed, per-request flat filenames cross this boundary; browser files remain
in the host's private temporary directory until verified and copied.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from typing import Callable
from uuid import uuid4

ENV_NAME = "SHUTONG_K12100_REPORT_EXCHANGE_DIR"
MAX_JSON = 1024 * 1024
MAX_PDF = 35 * 1024 * 1024
HEARTBEAT_TTL = 15
REQUEST_TTL = 30
WAIT_SECONDS = 480  # existing browser timeout is 420 seconds
VERSION = 1
_REQUEST = re.compile(r"request-([0-9a-f]{32})\.json\Z")
_ARTIFACT = re.compile(r"(?:request|claim|result)-[0-9a-f]{32}\.json\Z|[0-9a-f]{32}-[0-2]\.pdf\Z")
_ERRORS = {"K12100_LOGIN_REQUIRED", "K12100_CIRCUIT_BREAKER", "K12100_BROWSER_FAILED", "K12100_REPORT_EXCHANGE_INVALID"}
_META = ("external_exam_id", "exam_name", "exam_date", "grade", "academic_year", "exam_type")
_IDENTITY = {"report_id", "academic_year", "grade", "exam_type", "exam_sequence", "exam_date_ym"}


def configured_root() -> Path | None:
    raw = os.getenv(ENV_NAME, "").strip()
    return Path(raw) if raw and Path(raw).is_absolute() else None


def check_root(root: Path) -> None:
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o700 or info.st_uid != os.geteuid():
        raise PermissionError("report exchange must be an owned 0700 directory")


def _read(path: Path, limit: int) -> bytes:
    # O_NONBLOCK prevents an unexpected FIFO from blocking the host worker.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError("invalid exchange file")
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("exchange file too large")
    return data


def _read_json(path: Path) -> dict:
    value = json.loads(_read(path, MAX_JSON))
    if not isinstance(value, dict):
        raise ValueError("invalid exchange JSON")
    return value


def _write(path: Path, data: bytes) -> None:
    # A fresh O_EXCL file followed by rename never follows a destination symlink.
    fd, name = tempfile.mkstemp(prefix=".exchange-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _write_json(path: Path, value: dict) -> None:
    data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
    if len(data) > MAX_JSON:
        raise ValueError("exchange JSON too large")
    _write(path, data)


def mark_ready(root: Path) -> None:
    check_root(root)
    _write_json(root / "heartbeat.json", {"version": VERSION, "time": time.time()})


def ready(root: Path | None = None) -> bool:
    root = root if root is not None else configured_root()
    if root is None:
        return False
    try:
        check_root(root)
        hb = _read_json(root / "heartbeat.json")
        return hb.get("version") == VERSION and 0 <= time.time() - float(hb["time"]) <= HEARTBEAT_TTL
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _text(value, limit: int = 256) -> str:
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError("invalid exchange text")
    return value


def _request_args(value: dict) -> dict:
    if set(value) != {"version", "time", "max_exams", "skip_exam_ids", "skip_identities", "exam_keyword", "exam_date", "external_exam_id"}:
        raise ValueError("unexpected request fields")
    if value["version"] != VERSION or not 0 <= time.time() - float(value["time"]) <= REQUEST_TTL:
        raise ValueError("expired or incompatible request")
    maximum = value["max_exams"]
    ids, identities = value["skip_exam_ids"], value["skip_identities"]
    if type(maximum) is not int or not 1 <= maximum <= 3:
        raise ValueError("invalid max_exams")
    if not isinstance(ids, list) or len(ids) > 2000 or not isinstance(identities, list) or len(identities) > 2000:
        raise ValueError("invalid skip list")
    for row in identities:
        if not isinstance(row, dict) or set(row) - _IDENTITY:
            raise ValueError("invalid skip identity")
        for key, item in row.items():
            if item is not None and not (key == "exam_sequence" and type(item) is int):
                _text(item)
    return {"max_exams": maximum, "skip_exam_ids": {_text(item) for item in ids},
            "skip_identities": identities, "exam_keyword": _text(value["exam_keyword"]),
            "exam_date": _text(value["exam_date"], 32), "external_exam_id": _text(value["external_exam_id"])}


def _metadata(row: dict) -> dict:
    if not isinstance(row, dict):
        raise ValueError("invalid report metadata")
    return {key: _text(str(row[key])) for key in _META if row.get(key) is not None}


def _pdf(path: Path, row: dict) -> bytes:
    data = _read(path, MAX_PDF)
    if not data.startswith(b"%PDF-") or len(data) != row.get("byte_size") or hashlib.sha256(data).hexdigest() != row.get("sha256"):
        raise ValueError("report PDF integrity mismatch")
    return data


def _publish(root: Path, key: str, bundle: dict, private: Path, max_exams: int, error: str | None) -> None:
    if bundle.get("status") != "collected":
        raise ValueError("invalid report download status")
    downloads = bundle.get("downloads", [])
    home = bundle.get("home_exams", [])
    failures = bundle.get("failures", [])
    if not isinstance(downloads, list) or len(downloads) > max_exams or not isinstance(home, list) or len(home) > 2000 or not isinstance(failures, list) or len(failures) > 2000:
        raise ValueError("invalid report result counts")
    out = []
    for index, row in enumerate(downloads):
        source = Path(row["file"])
        if not source.is_absolute() or not source.resolve().is_relative_to(private.resolve()):
            raise ValueError("report escaped private staging directory")
        data = _pdf(source, row)
        filename = f"{key}-{index}.pdf"
        _write(root / filename, data)
        out.append({**_metadata(row), "file": filename,
                    "suggested_filename": _text(str(row.get("suggested_filename") or "report.pdf")),
                    "sha256": row["sha256"], "byte_size": row["byte_size"]})
    clean_home = [{**_metadata(row), "already_synced": bool(row.get("already_synced")),
                   "matched_report_id": _text(str(row.get("matched_report_id") or ""))} for row in home]
    clean_failures = []
    for row in failures:
        code = str(row.get("code", ""))
        if not re.fullmatch(r"K12100_[A-Z0-9_]{1,80}", code):
            code = "K12100_BROWSER_FAILED"
        clean_failures.append({**_metadata(row), "code": code, "reason": code})
    # Publish the manifest last, only after every PDF has been written.
    _write_json(root / f"result-{key}.json", {"version": VERSION, "error": error,
        "bundle": {"status": "collected", "home_exams": clean_home, "downloads": out, "failures": clean_failures}})


def serve_once(root: Path, private_root: Path, downloader: Callable, *,
               reflection_collector: Callable | None = None) -> bool:
    """One host worker (caller holds private flock). Downloader returns (bundle, error)."""
    check_root(root)
    for request in sorted(root.glob("request-*.json")):
        match = _REQUEST.fullmatch(request.name)
        if not match:
            continue
        key = match[1]
        claim = root / f"claim-{key}.json"
        if claim.exists() or claim.is_symlink() or (root / f"result-{key}.json").exists():
            request.unlink(missing_ok=True)
            continue
        try:
            os.replace(request, claim)
        except FileNotFoundError:
            continue
        # Idle heartbeat is deliberately absent during a claimed job.
        (root / "heartbeat.json").unlink(missing_ok=True)
        error = "K12100_REPORT_EXCHANGE_INVALID"
        try:
            raw_request = _read_json(claim)
            if raw_request.get("kind") == "reflection":
                target = _reflection_args(raw_request)
                if reflection_collector is None:
                    raise ValueError("reflection collector not enabled")
                error = "K12100_BROWSER_FAILED"
                bundle, reported_error = reflection_collector(target)
                if reported_error not in _ERRORS | {None}:
                    raise ValueError("unknown collection error")
                if reported_error is not None or bundle is None:
                    error = reported_error or error
                    raise RuntimeError("reflection collection failed")
                error = "K12100_REPORT_EXCHANGE_INVALID"
                _write_json(root / f"result-{key}.json", {"version": VERSION, "kind": "reflection",
                    "error": None, "bundle": _reflection_packet(bundle, target)})
            else:
                args = _request_args(raw_request)
                error = "K12100_BROWSER_FAILED"
                with tempfile.TemporaryDirectory(prefix="report-run-", dir=private_root) as directory:
                    private = Path(directory)
                    bundle, reported_error = downloader(private, args)
                    if reported_error not in _ERRORS | {None}:
                        raise ValueError("unknown download error")
                    if bundle is None:
                        error = reported_error or error
                        raise RuntimeError("download failed")
                    error = "K12100_REPORT_EXCHANGE_INVALID"
                    _publish(root, key, bundle, private, args["max_exams"], reported_error)
        except Exception:
            for index in range(3):
                (root / f"{key}-{index}.pdf").unlink(missing_ok=True)
            _write_json(root / f"result-{key}.json", {"version": VERSION, "error": error, "bundle": None})
        finally:
            claim.unlink(missing_ok=True)
        return True
    return False


def collect(root: Path, download_dir: Path, *, skip_exam_ids: set[str], skip_identities: list[dict],
            max_exams: int, exam_keyword: str = "", exam_date: str = "", external_exam_id: str = "",
            wait_seconds: float = WAIT_SECONDS) -> tuple[dict | None, str | None]:
    """API side: submit bounded data only; copy verified results into its own temp dir."""
    if not ready(root):
        raise RuntimeError("K12100_LOCAL_RUNNER_UNAVAILABLE: 宿主机报告执行器未就绪")
    key = uuid4().hex
    request = root / f"request-{key}.json"
    result = root / f"result-{key}.json"
    payload = {"version": VERSION, "time": time.time(), "max_exams": max_exams,
               "skip_exam_ids": sorted(skip_exam_ids), "skip_identities": skip_identities,
               "exam_keyword": exam_keyword, "exam_date": exam_date, "external_exam_id": external_exam_id}
    _request_args(payload)
    try:
        _write_json(request, payload)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            try:
                response = _read_json(result)
            except FileNotFoundError:
                time.sleep(0.2)
                continue
            error, bundle = response.get("error"), response.get("bundle")
            if response.get("version") != VERSION or error not in _ERRORS | {None}:
                raise ValueError("invalid exchange response")
            if bundle is None and error:
                return None, error
            if not isinstance(bundle, dict) or bundle.get("status") != "collected":
                raise ValueError("invalid exchange bundle")
            downloads = bundle.get("downloads")
            if not isinstance(downloads, list) or len(downloads) > max_exams:
                raise ValueError("invalid exchange downloads")
            for index, row in enumerate(downloads):
                filename = f"{key}-{index}.pdf"
                if row.get("file") != filename:
                    raise ValueError("unexpected exchange filename")
                data = _pdf(root / filename, row)
                dest = download_dir / f"report-{index}.pdf"
                dest.write_bytes(data)
                row["file"] = str(dest)
            return bundle, error
        raise RuntimeError("K12100_BROWSER_FAILED: 等待宿主机报告执行器超时")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RuntimeError("K12100_REPORT_EXCHANGE_INVALID: 报告交接校验失败") from exc
    finally:
        request.unlink(missing_ok=True)
        result.unlink(missing_ok=True)
        for index in range(3):
            (root / f"{key}-{index}.pdf").unlink(missing_ok=True)


def purge_stale(root: Path) -> None:
    """Remove only known protocol artifacts after crash/timeout; never follow links."""
    cutoff = time.time() - 3600
    for path in root.iterdir():
        if _ARTIFACT.fullmatch(path.name) or re.fullmatch(r"\.exchange-[A-Za-z0-9_]+", path.name):
            try:
                if path.lstat().st_mtime < cutoff and not stat.S_ISDIR(path.lstat().st_mode):
                    path.unlink(missing_ok=True)
            except FileNotFoundError:
                pass


# Reflection packets use the same private request/claim/result channel as reports.
# Only the fields consumed by incremental matching and local cropping may cross it.
_REFLECTION_EXAM_FIELDS = ("examName", "exam_name", "title", "examDate", "exam_date",
                           "external_exam_id", "examId", "platformExamId", "externalExamId")
_REFLECTION_QUESTION_FIELDS = ("id", "questionId", "questionName", "question_label", "titleType",
                               "questionTypeName", "question_type", "answer", "questionAnswer",
                               "student_answer_text", "correct_answer_text", "score", "fullScore",
                               "earned_points", "max_points")
_REFLECTION_SUBJECT_FIELDS = ("subjectName", "subject_cn", "subject", "subjectCode",
                              "external_exam_id", "examId", "platformExamId", "externalExamId")


def _reflection_args(value: dict) -> dict:
    from datetime import date

    if set(value) != {"version", "time", "kind", "exam_name", "exam_date", "external_exam_id"}:
        raise ValueError("unexpected reflection request fields")
    if value["kind"] != "reflection" or value["version"] != VERSION:
        raise ValueError("invalid reflection request")
    if not 0 <= time.time() - float(value["time"]) <= REQUEST_TTL:
        raise ValueError("expired reflection request")
    name = _text(value["exam_name"]).strip()
    day = _text(value["exam_date"], 10)
    external_id = _text(value["external_exam_id"]).strip()
    if not name or date.fromisoformat(day).isoformat() != day:
        raise ValueError("missing exact reflection identity")
    return {"exam_name": name, "exam_date": day, "external_exam_id": external_id}


def _reflection_identity(value):
    import unicodedata

    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(value or ""))).casefold()


def _reflection_scalars(row: dict, fields: tuple) -> dict:
    import math

    if not isinstance(row, dict):
        raise ValueError("invalid reflection row")
    clean = {}
    for key in fields:
        value = row.get(key)
        if value is None:
            continue
        if isinstance(value, str):
            clean[key] = _text(value, 16384 if key in {"answer", "questionAnswer", "student_answer_text", "correct_answer_text"} else 256)
        elif type(value) in (int, float) and math.isfinite(value):
            clean[key] = value
        else:
            raise ValueError("invalid reflection scalar")
    return clean


def _reflection_rows(value, limit: int) -> list:
    if not isinstance(value, list) or len(value) > limit or any(not isinstance(row, dict) for row in value):
        raise ValueError("invalid reflection rows")
    return value


def reflection_source_id(packet: dict) -> str:
    keys = ("external_exam_id", "examId", "platformExamId", "externalExamId")
    def read_ids(row):
        if not isinstance(row, dict):
            raise ValueError("invalid reflection identity row")
        found = set()
        for key in keys:
            value = row.get(key)
            if value is None or value == "":
                continue
            if type(value) not in (str, int):
                raise ValueError("invalid reflection ID")
            if type(value) is int and abs(value) > 9007199254740991:
                raise ValueError("unsafe numeric reflection ID")
            value = str(value).strip()
            if value:
                found.add(value)
        if len(found) > 1:
            raise ValueError("conflicting reflection IDs")
        return found
    top = read_ids(packet)
    subjects = packet.get("subjects")
    if subjects is None:
        subjects = []
    if not isinstance(subjects, list):
        raise ValueError("invalid reflection subjects")
    per_subject = [read_ids(s) for s in subjects]
    all_ids = top.union(*per_subject)
    if len(all_ids) > 1:
        raise ValueError("conflicting reflection IDs")
    if all_ids and not top and not all(per_subject):
        raise ValueError("incomplete reflection subject identity")
    return next(iter(all_ids), "")


def _reflection_packet(bundle: dict, target: dict) -> dict:
    """Project a single independently identified exam; never synthesize source identity."""
    if not isinstance(bundle, dict) or bundle.get("status") != "collected":
        raise ValueError("invalid reflection collection")
    exams = _reflection_rows(bundle.get("exams"), 1)
    if len(exams) != 1:
        raise ValueError("reflection exam identity ambiguous")
    raw = exams[0]
    clean = _reflection_scalars(raw, _REFLECTION_EXAM_FIELDS)
    source_id = reflection_source_id(raw)
    dates = {str(clean[k]).strip().replace("/", "-").replace(".", "-") for k in ("examDate", "exam_date") if clean.get(k)}
    names = {_reflection_identity(clean[k]) for k in ("examName", "exam_name", "title") if clean.get(k)}
    target_id = target["external_exam_id"]
    if target_id and source_id != target_id:
        raise ValueError("reflection external identity mismatch")
    if dates != {target["exam_date"]} or len(names) != 1 or "" in names:
        raise ValueError("reflection date or name mismatch")
    if not target_id and names != {_reflection_identity(target["exam_name"])}:
        raise ValueError("reflection name mismatch")
    subjects = []
    seen = set()
    for subject in _reflection_rows(raw.get("subjects"), 8):
        projected = _reflection_scalars(subject, _REFLECTION_SUBJECT_FIELDS)
        name = _reflection_identity(projected.get("subjectName") or projected.get("subject_cn") or projected.get("subject"))
        if not name or name in seen:
            raise ValueError("reflection subject missing or repeated")
        seen.add(name)
        questions = _reflection_rows((subject.get("small_questions") or subject.get("smallQuestions") or []), 400)
        if not questions:
            raise ValueError("reflection subject has no questions")
        projected["smallQuestions"] = [_reflection_scalars(q, _REFLECTION_QUESTION_FIELDS) for q in questions]
        pages = []
        for page in _reflection_rows((subject.get("card_pages") or subject.get("cardPages") or []), 20):
            qvos = []
            for question in _reflection_rows((page.get("questionVOS") or []), 400):
                q = _reflection_scalars(question, _REFLECTION_QUESTION_FIELDS)
                q["pagePaintingVOS"] = [_reflection_scalars(region, ("page", "x", "y", "w", "h"))
                    for region in _reflection_rows((question.get("pagePaintingVOS") or []), 32)]
                qvos.append(q)
            pages.append({"questionVOS": qvos})
        projected["cardPages"] = pages
        subjects.append(projected)
    if not subjects:
        raise ValueError("reflection collection has no subjects")
    clean["subjects"] = subjects
    return {"status": "collected", "exams": [clean]}


def collect_reflection(root: Path, *, exam_name: str, exam_date: str, external_exam_id: str = "",
                       wait_seconds: float = WAIT_SECONDS) -> tuple[dict | None, str | None]:
    """API side of the same exchange; no PDFs, card URLs or credentials are transferred."""
    if not ready(root):
        raise RuntimeError("K12100_LOCAL_RUNNER_UNAVAILABLE: 宿主机执行器未就绪")
    key = uuid4().hex
    request, result = root / f"request-{key}.json", root / f"result-{key}.json"
    payload = {"version": VERSION, "time": time.time(), "kind": "reflection", "exam_name": exam_name,
               "exam_date": exam_date, "external_exam_id": external_exam_id}
    target = _reflection_args(payload)
    try:
        _write_json(request, payload)
        deadline = time.monotonic() + wait_seconds
        while time.monotonic() < deadline:
            try:
                response = _read_json(result)
            except FileNotFoundError:
                time.sleep(0.2)
                continue
            error, bundle = response.get("error"), response.get("bundle")
            if response.get("version") != VERSION or error not in _ERRORS | {None}:
                raise ValueError("invalid reflection response")
            if bundle is None and error:
                return None, error
            if error is not None or response.get("kind") != "reflection":
                raise ValueError("invalid reflection response kind or partial result")
            projected = _reflection_packet(bundle, target)
            if projected != bundle:
                raise ValueError("unexpected reflection fields")
            return projected, None
        raise RuntimeError("K12100_BROWSER_FAILED: 等待宿主机复盘采集超时")
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise RuntimeError("K12100_REPORT_EXCHANGE_INVALID: 复盘交接校验失败") from exc
    finally:
        request.unlink(missing_ok=True)
        result.unlink(missing_ok=True)
