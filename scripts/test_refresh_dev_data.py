"""Synthetic transfer tests: never connect to a persistent or production database."""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
from types import SimpleNamespace
from datetime import date, datetime, timezone

import sqlalchemy as sa

import refresh_dev_data as r

ROOT = Path(__file__).resolve().parents[1]


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="pageboy-transfer-synthetic-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def tar(self, members, *, manifest=True):
        archive = self.root / "synthetic.tar"
        files = {}
        with tarfile.open(archive, "w") as out:
            for name, content in members:
                info = tarfile.TarInfo(name)
                if isinstance(content, tarfile.TarInfo):
                    out.addfile(content)
                    continue
                info.size = len(content)
                out.addfile(info, io.BytesIO(content))
                files[name] = {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
            if manifest:
                raw = json.dumps({"format": 1, "files": files}).encode()
                info = tarfile.TarInfo("manifest.json")
                info.size = len(raw)
                out.addfile(info, io.BytesIO(raw))
        return archive

    def test_portable_value_types(self):
        values = [("string", "虚构测试数据"), ("integer", 7), ("float", 1.25),
                  ("boolean", True), ("date", date(2026, 1, 2)),
                  ("datetime", datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc))]
        for kind, value in values:
            with self.subTest(kind=kind):
                self.assertEqual(r.unpack_value(r.pack_value(value, kind), kind), value)
                self.assertIsNone(r.unpack_value(r.pack_value(None, kind), kind))

    def test_json_null_keeps_sql_null_distinct(self):
        sql_null = r.pack_value(None, "json")
        json_null = r.pack_value("null", "json")
        self.assertNotEqual(sql_null, json_null)
        self.assertIsNone(r.unpack_value(sql_null, "json"))
        self.assertEqual(r.unpack_value(json_null, "json"), "null")

    def test_row_digest_order_independent(self):
        self.assertEqual(r.canonical_rows([[1, "a"], [2, None]]),
                         r.canonical_rows([[2, None], [1, "a"]]))
        self.assertNotEqual(r.canonical_rows([[1]]), r.canonical_rows([[2]]))

    def test_snapshot_independent_of_physical_column_order(self):
        results = []
        for definition in ("a TEXT NOT NULL,b INTEGER", "b INTEGER,a TEXT NOT NULL"):
            engine = sa.create_engine("sqlite:///:memory:")
            self.addCleanup(engine.dispose)
            with engine.begin() as conn:
                conn.exec_driver_sql("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL PRIMARY KEY)")
                conn.exec_driver_sql("INSERT INTO alembic_version VALUES ('0023')")
                conn.exec_driver_sql("CREATE TABLE specimen(" + definition + ")")
                conn.exec_driver_sql("INSERT INTO specimen(a,b) VALUES ('synthetic',7)")
                results.append(r.snapshot(conn)["tables"])
        self.assertEqual(results[0], results[1])

    def test_refuse_archive_traversal(self):
        bundle = self.tar([("../escape", b"synthetic")])
        with self.assertRaises((ValueError, RuntimeError)):
            r.unpack_bundle(bundle, self.root / "stage")
        self.assertFalse((self.root / "escape").exists())

    def test_refuse_archive_link(self):
        for typ in (tarfile.SYMTYPE, tarfile.LNKTYPE):
            with self.subTest(type=typ):
                link = tarfile.TarInfo("data/attachments/link")
                link.type = typ
                link.linkname = "/etc/passwd"
                bundle = self.tar([("ignored", link)])
                with self.assertRaises((ValueError, RuntimeError)):
                    r.unpack_bundle(bundle, self.root / "stage")

    def test_refuse_nonempty_destination(self):
        dest = self.root / "stage"
        dest.mkdir(mode=0o700)
        marker = dest / "retained"
        marker.write_bytes(b"synthetic old data")
        bundle = self.tar([("db.json", b"{}")])
        with self.assertRaises((ValueError, RuntimeError)):
            r.unpack_bundle(bundle, dest)
        self.assertEqual(marker.read_bytes(), b"synthetic old data")

    def test_refuse_symlink_destination(self):
        target = self.root / "target"
        target.mkdir(mode=0o700)
        link = self.root / "link"
        link.symlink_to(target, target_is_directory=True)
        with self.assertRaises((ValueError, RuntimeError)):
            r.safe_private(link)

    def test_refuse_production_destination(self):
        dest = self.root / "production"
        dest.mkdir(mode=0o700)
        with self.assertRaises((ValueError, RuntimeError)):
            r.safe_private(dest)

    def test_refuse_public_destination(self):
        dest = self.root / "public"
        dest.mkdir(mode=0o755)
        dest.chmod(0o755)
        with self.assertRaises((ValueError, RuntimeError)):
            r.safe_private(dest)

    def source_snapshot(self):
        db = self.root / "source.sqlite3"
        env = {**os.environ, "DATABASE_URL": f"sqlite+pysqlite:///{db}",
               "SHUTONG_ENV": "test", "PAGEBOY_HOME": str(self.root / "home"),
               "PYTHONPATH": str(ROOT / "services/api")}
        result = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "0023"],
                                cwd=ROOT / "services/api", env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        with sqlite3.connect(db) as conn:
            conn.execute("INSERT INTO source_documents "
                         "(id,title,subject,rights_status,verified,created_at) VALUES (?,?,?,?,?,?)",
                         ("synthetic-source", "虚构测试数据", "math", "unknown", False,
                          "2026-01-02 03:04:00.000000"))
            conn.execute("INSERT INTO research_runs "
                         "(id,subject,target_year,kind,rule_version,data_scope,output,review_status,created_at) "
                         "VALUES (?,?,?,?,?,?,?,?,?)", ("synthetic-research", "math", 2026,
                         "statistics", "synthetic", '{"label":"虚构测试数据","nested":[null,true,1]}',
                         "null", "pending", "2026-01-02 03:04:00.000000"))
        engine = sa.create_engine(f"sqlite+pysqlite:///{db}")
        self.addCleanup(engine.dispose)
        with engine.connect() as conn:
            return r.snapshot(conn)

    def test_full_schema_stage_roundtrip(self):
        snapshot = self.source_snapshot()
        bundle = self.tar([("db.json", json.dumps(snapshot).encode())])
        digest = hashlib.sha256(bundle.read_bytes()).hexdigest()
        dest = self.root / "stage"
        r.stage(bundle, dest, digest)
        db = dest / "data/shutong-dev.sqlite3"
        engine = sa.create_engine(f"sqlite+pysqlite:///{db}")
        self.addCleanup(engine.dispose)
        with engine.connect() as conn:
            restored = r.snapshot(conn)
        self.assertEqual(restored["tables"], snapshot["tables"])

    def test_wrong_bundle_digest_rejected(self):
        bundle = self.tar([("db.json", b"{}")])
        with self.assertRaises((ValueError, RuntimeError)):
            r.stage(bundle, self.root / "stage", "0" * 64)

    def test_unknown_revision_rejected(self):
        snapshot = self.source_snapshot()
        table = snapshot["tables"]["alembic_version"]
        table["rows"] = [["unknown_revision"]]
        table["sha256"] = r.canonical_rows(table["rows"])
        bundle = self.tar([("db.json", json.dumps(snapshot).encode())])
        with self.assertRaisesRegex(ValueError, "unknown migration"):
            r.stage(bundle, self.root / "stage", r.sha(bundle))

    def test_archive_inventory_digest_failure(self):
        bundle = self.tar([("db.json", b"{}")])
        with tarfile.open(bundle, "a") as archive:
            entry = tarfile.TarInfo("data/attachments/extra")
            entry.size = 1
            archive.addfile(entry, io.BytesIO(b"x"))
        with self.assertRaisesRegex(ValueError, "archive inventory mismatch"):
            r.unpack_bundle(bundle, self.root / "stage")

    def test_unknown_table_rejected(self):
        snapshot = self.source_snapshot()
        snapshot["tables"]["unexpected_table"] = {
            "columns": [], "rows": [], "count": 0, "sha256": r.canonical_rows([])}
        bundle = self.tar([("db.json", json.dumps(snapshot).encode())])
        with self.assertRaisesRegex(ValueError, "unknown or missing table"):
            r.stage(bundle, self.root / "stage", r.sha(bundle))

    def install_fixture(self):
        dev = self.root / "development"
        dev.mkdir(mode=0o700)
        (dev / "home.json").write_text(json.dumps(dict(format_version=1,
            workspace_id="pageboy-development", environment="development")))
        (dev / "env").mkdir(mode=0o700)
        (dev / "env/dev.env").write_bytes(b"SHUTONG_ADMIN_TOKEN=synthetic-token\n")
        (dev / "data").mkdir(mode=0o700)
        (dev / "data/old.txt").write_bytes(b"synthetic old data")
        stage = self.root / "stage"
        stage.mkdir(mode=0o700)
        (stage / "data").mkdir(mode=0o700)
        new = stage / "data/new.txt"
        new.write_bytes(b"synthetic new data")
        (stage / "READY.json").write_text(json.dumps({"files": {"new.txt": r.sha(new)}}))
        return dev, stage

    def test_install_and_rollback_restore_data_and_credentials(self):
        dev, stage = self.install_fixture()
        old_env = (dev / "env/dev.env").read_bytes()
        with mock.patch.object(r, "DEV", dev), mock.patch.object(r, "stopped"):
            r.install(stage)
            self.assertEqual((dev / "data/new.txt").read_bytes(), b"synthetic new data")
            self.assertIn(b"SHUTONG_ADMIN_TOKEN=synthetic-token", (dev / "env/dev.env").read_bytes())
            backup, = dev.glob("refresh-backup-*")
            r.rollback(backup)
        self.assertEqual((dev / "data/old.txt").read_bytes(), b"synthetic old data")
        self.assertEqual((dev / "env/dev.env").read_bytes(), old_env)
        self.assertFalse((dev / "data/new.txt").exists())

    def test_install_config_failure_restores_old_data(self):
        dev, stage = self.install_fixture()
        env_file = dev / "env/dev.env"
        original = Path.write_bytes
        old_env = env_file.read_bytes()
        failed = False

        def fail_once(path, content):
            nonlocal failed
            if path == env_file and not failed:
                failed = True
                raise OSError("synthetic config failure")
            return original(path, content)

        with mock.patch.object(r, "DEV", dev), mock.patch.object(r, "stopped"), \
                mock.patch.object(Path, "write_bytes", fail_once):
            with self.assertRaisesRegex(OSError, "synthetic config failure"):
                r.install(stage)
        self.assertTrue(failed)
        self.assertEqual((dev / "data/old.txt").read_bytes(), b"synthetic old data")
        self.assertEqual(env_file.read_bytes(), old_env)

    def test_export_enforces_read_only_before_snapshot(self):
        engine = mock.MagicMock()
        engine.dialect.name = "postgresql"
        conn = engine.connect.return_value.execution_options.return_value.__enter__.return_value
        conn.exec_driver_sql.return_value.scalar.return_value = "on"
        output = io.BytesIO()
        source = self.root / "source"
        source.mkdir(mode=0o700)
        school = self.root / "school-exams"
        school.mkdir(mode=0o700)
        (school / "synthetic-paper.pdf").write_bytes(b"synthetic school paper")
        db = self.source_snapshot()

        def take_snapshot(c):
            self.assertEqual(c, conn)
            self.assertEqual(conn.exec_driver_sql.call_args_list[:2], [
                mock.call("SET TRANSACTION READ ONLY"), mock.call("SHOW transaction_read_only")])
            return db

        with mock.patch("sqlalchemy.create_engine", return_value=engine), \
                mock.patch.object(r, "snapshot", side_effect=take_snapshot) as snap, \
                mock.patch.object(r, "ROOTS", {"attachments": str(source), "school-exams": str(school)}), \
                mock.patch.object(r.sys, "stdout", SimpleNamespace(buffer=output)), \
                mock.patch.dict(os.environ, {"SHUTONG_ENV": "production", "DATABASE_URL": "postgresql://synthetic"}):
            r.export()
        engine.connect.return_value.execution_options.assert_called_once_with(isolation_level="REPEATABLE READ")
        snap.assert_called_once()
        with tarfile.open(fileobj=io.BytesIO(output.getvalue())) as archive:
            self.assertEqual(set(archive.getnames()), {"db.json", "data/school-exams/synthetic-paper.pdf", "manifest.json"})

    def test_rollback_config_failure_preserves_active_state(self):
        dev, stage = self.install_fixture()
        env_file = dev / "env/dev.env"
        with mock.patch.object(r, "DEV", dev), mock.patch.object(r, "stopped"):
            r.install(stage)
            active_env = env_file.read_bytes()
            backup, = dev.glob("refresh-backup-*")
            original = Path.write_bytes
            failed = False

            def fail_once(path, content):
                nonlocal failed
                if path == env_file and not failed:
                    failed = True
                    raise OSError("synthetic rollback config failure")
                return original(path, content)

            with mock.patch.object(Path, "write_bytes", fail_once):
                with self.assertRaisesRegex(OSError, "synthetic rollback config failure"):
                    r.rollback(backup)
        self.assertTrue(failed)
        self.assertEqual((dev / "data/new.txt").read_bytes(), b"synthetic new data")
        self.assertEqual(env_file.read_bytes(), active_env)
        self.assertEqual((backup / "data/old.txt").read_bytes(), b"synthetic old data")

    def test_export_read_only_check_failure_emits_no_bundle(self):
        engine = mock.MagicMock()
        engine.dialect.name = "postgresql"
        conn = engine.connect.return_value.execution_options.return_value.__enter__.return_value
        conn.exec_driver_sql.return_value.scalar.return_value = "off"
        output = io.BytesIO()
        with mock.patch("sqlalchemy.create_engine", return_value=engine), \
                mock.patch.object(r, "snapshot") as snap, \
                mock.patch.object(r.sys, "stdout", SimpleNamespace(buffer=output)), \
                mock.patch.dict(os.environ, {"SHUTONG_ENV": "production", "DATABASE_URL": "postgresql://synthetic"}):
            with self.assertRaisesRegex(ValueError, "read-only transaction missing"):
                r.export()
        snap.assert_not_called()
        self.assertEqual(output.getvalue(), b"")


if __name__ == "__main__":
    unittest.main()
