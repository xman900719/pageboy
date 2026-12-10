#!/usr/bin/env python3
"""Host-only K12100 report runner; no database connection, no network listener."""
import fcntl
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services/api"))
from shutong import k12100_report_exchange as exchange
from shutong import k12100_backfill as backfill
from shutong.k12100_report_sync import _download_reports_with_browser, _BrowserInterruptedWithPartial
from shutong.home import get_env_home


def collect_reflection(config_dir: Path, target: dict):
    try:
        creds = backfill.parse_secure_env_file(config_dir / "k12100.env")
        bundle = backfill._collect_with_browser(
            config_dir=config_dir, creds=creds, exam_keyword=target["exam_name"],
            max_exams=1, fetch_card_images=False, headless=True,
            exact_exam_date=target["exam_date"], external_exam_id=target["external_exam_id"],
        )
        return bundle, None
    except RuntimeError as exc:
        code = str(exc).partition(":")[0]
        return None, code if code in exchange._ERRORS else "K12100_BROWSER_FAILED"


def main() -> None:
    if os.geteuid() == 0 or backfill._is_isolated_container():
        raise SystemExit("host-only non-root runner required")
    os.umask(0o077)
    # Production identity is verified; the exchange directory is a sibling, never a child of credentials.
    home = get_env_home("production", require_identity=True)
    root = home / "k12100-report-exchange"
    exchange.check_root(root)
    cfg = backfill.resolve_k12100_config_dir(environment="production")
    if cfg != (home / "k12100").resolve():
        raise SystemExit("unexpected production credential directory")
    backfill.assert_private_path_mode(cfg, 0o700)
    if not backfill.get_k12100_runtime_status(cfg)["can_run_local"]:
        raise SystemExit("host browser or credentials not ready")
    lock = os.open(cfg / ".report-runner.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(lock, "wb") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def download(private: Path, args: dict):
            creds = backfill.parse_secure_env_file(cfg / "k12100.env")
            try:
                return _download_reports_with_browser(config_dir=cfg, creds=creds,
                    headless=True, download_dir=private, **args), None
            except _BrowserInterruptedWithPartial as exc:
                return exc.partial_bundle, exc.code
            except RuntimeError as exc:
                code = str(exc).partition(":")[0]
                return None, code if code in exchange._ERRORS else "K12100_BROWSER_FAILED"

        try:
            while True:
                exchange.purge_stale(root)
                exchange.mark_ready(root)
                exchange.serve_once(root, cfg, download, reflection_collector=lambda target: collect_reflection(cfg, target))
                time.sleep(1)
        finally:
            (root / "heartbeat.json").unlink(missing_ok=True)


if __name__ == "__main__":
    main()
