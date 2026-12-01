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


def serve_once(root: Path, private_root: Path, downloader: Callable) -> bool:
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
            args = _request_args(_read_json(claim))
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
