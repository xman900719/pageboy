#!/usr/bin/env python3
"""Owner read-only production export and isolated development refresh. No app startup."""
from __future__ import annotations
import argparse
from datetime import date, datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import sqlite3
import stat
import subprocess
import sys
import tarfile
import uuid

DEV = Path('/media/xc/backup_ext4/pageboy-home/development')
REPO = Path(__file__).resolve().parents[1]
ROOTS = {'attachments': '/var/lib/shutong/attachments',
         'school-exams': '/var/lib/shutong/attachments/school-exams',
         'curriculum_standards': '/app/private-data/curriculum_standards',
         'exam_bank_2018_2025': '/var/lib/shutong/exam_bank_2018_2025'}


def need(ok, message):
    if not ok:
        raise ValueError('REFUSED: ' + message)


def raw_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def canonical_rows(rows):
    return hashlib.sha256(b'\n'.join(sorted(raw_json(r) for r in rows))).hexdigest()


def pack_value(value, kind):
    if value is None:
        return None
    if kind == 'datetime':
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()
    if kind == 'date':
        return value.isoformat() if isinstance(value, date) else value
    if kind == 'json':
        return raw_json(json.loads(value)).decode()
    if kind == 'boolean':
        return bool(value)
    return value


def unpack_value(value, kind):
    if value is None:
        return None
    if kind == 'datetime':
        return datetime.fromisoformat(value)
    if kind == 'date':
        return date.fromisoformat(value)
    # JSON remains raw JSON text; direct SQLite insertion preserves SQL NULL vs JSON null.
    return value


def kind_of(column):
    from sqlalchemy import Boolean, Date, DateTime, Float, Integer, JSON, String
    for typ, name in ((Boolean, 'boolean'), (DateTime, 'datetime'), (Date, 'date'),
                      (JSON, 'json'), (Integer, 'integer'), (Float, 'float'), (String, 'string')):
        if isinstance(column.type, typ):
            return name
    raise ValueError('REFUSED: unsupported column type')


def snapshot(conn):
    from sqlalchemy import MetaData, Text, cast, select
    metadata = MetaData()
    metadata.reflect(bind=conn, schema='public' if conn.dialect.name == 'postgresql' else None)
    tables = {}
    for _, table in sorted(metadata.tables.items()):
        name = table.name
        ordered = sorted(table.columns, key=lambda c: c.name)
        columns = [{'name': c.name, 'kind': kind_of(c), 'nullable': c.nullable} for c in ordered]
        selected = [cast(c, Text) if d['kind'] == 'json' else c for c, d in zip(ordered, columns)]
        rows = [[pack_value(v, d['kind']) for v, d in zip(row, columns)] for row in conn.execute(select(*selected))]
        tables[name] = dict(columns=columns, rows=rows, count=len(rows), sha256=canonical_rows(rows))
    need('alembic_version' in tables and tables['alembic_version']['count'] == 1, 'missing migration identity')
    return dict(format=1, captured_at=datetime.now(timezone.utc).isoformat(), app_revision=os.getenv('SHUTONG_APP_REVISION', 'unverified'), tables=tables)


def member_name(name):
    p = PurePosixPath(name)
    need(name == str(p) and not p.is_absolute() and '..' not in p.parts and '\\' not in name, 'unsafe archive path')
    need(name in ('db.json', 'manifest.json') or (len(p.parts) >= 3 and p.parts[0] == 'data' and p.parts[1] in ROOTS), 'unknown archive member')
    return p


def file_refs(db, root):
    """Validate all five persisted attachment references, including old flat blobs."""
    inventory = root if isinstance(root, dict) else None
    def location(relative):
        path = PurePosixPath(relative)
        need(not path.is_absolute() and '..' not in path.parts and '\\' not in relative, 'unsafe reference path')
        return inventory.get('data/' + relative, Path('/nonexistent-refresh-file')) if inventory is not None else root / relative
    bank_path = location('exam_bank_2018_2025/manifest.json')
    bank = json.loads(bank_path.read_text()) if bank_path.exists() else {'entries': []}
    mapped = {e['attachment_id']: e for e in bank['entries']}
    names = ('source_attachments', 'school_paper_attachments', 'school_exam_papers',
             'school_exam_reports', 'school_exam_report_attachments')
    for name in names:
        need(name in db['tables'], 'missing attachment table')
        data = db['tables'][name]
        for row in data['rows']:
            r = dict(zip((c['name'] for c in data['columns']), row))
            rel = r.get('relative_path')
            if name == 'source_attachments' and r['id'] in mapped:
                e = mapped[r['id']]
                need(all(e[k] == r[v] for k, v in (('source_document_id', 'source_document_id'), ('storage_key', 'storage_key'), ('sha256', 'sha256'), ('bytes', 'byte_size'))), 'corpus identity mismatch')
                p = location('exam_bank_2018_2025/' + e['raw'])
            elif rel:
                p = location('school-exams/' + rel)
            else:
                need(re.fullmatch('[0-9a-f]{32}', r['storage_key']) is not None, 'invalid storage key')
                p = location('attachments/' + r['storage_key'])
            need(not p.is_symlink() and (inventory is not None or p.resolve().is_relative_to(root.resolve())), 'attachment path escape')
            need(p.is_file() and p.stat().st_size == r['byte_size'] and sha(p) == r['sha256'], 'attachment missing or digest mismatch')
    if bank_path.exists():
        for e in bank['entries']:
            p = location('exam_bank_2018_2025/' + e['processed'])
            need((inventory is not None or p.resolve().is_relative_to(root.resolve())) and p.is_file() and sha(p) == e['processed_sha256'], 'corpus processed digest mismatch')


def export():
    from sqlalchemy import create_engine
    need(os.getenv('SHUTONG_ENV') in ('prod', 'production'), 'export requires production identity')
    engine = create_engine(os.environ['DATABASE_URL'])
    need(engine.dialect.name == 'postgresql', 'export requires PostgreSQL')
    with engine.connect().execution_options(isolation_level='REPEATABLE READ') as conn:
        with conn.begin():
            conn.exec_driver_sql('SET TRANSACTION READ ONLY')
            need(conn.exec_driver_sql('SHOW transaction_read_only').scalar() == 'on', 'read-only transaction missing')
            db = snapshot(conn)
            # File roots are fixed container paths; never traverse production credentials or host directories.
            for name, value in ROOTS.items():
                path = Path(value)
                need(path.is_dir() and path.resolve() == path, 'missing or linked data root: ' + name)
            files = {}
            for name, value in ROOTS.items():
                for p in sorted(Path(value).rglob('*')):
                    if name == 'attachments' and p.is_relative_to(Path(ROOTS['school-exams'])):
                        continue
                    need(not p.is_symlink(), 'source symlink')
                    if p.is_dir():
                        continue
                    need(p.is_file() and p.stat().st_nlink == 1, 'source special/hardlinked file')
                    files['data/' + name + '/' + p.relative_to(value).as_posix()] = p
            bank_manifest = files.get('data/exam_bank_2018_2025/manifest.json')
            if bank_manifest is not None:
                need(sha(bank_manifest) == os.getenv('SHUTONG_EXAM_BANK_MANIFEST_SHA256', ''), 'production corpus manifest pin mismatch')
                need(json.loads(bank_manifest.read_bytes()).get('environment') == 'production', 'production corpus identity mismatch')
            else:
                need(not os.getenv('SHUTONG_EXAM_BANK_MANIFEST_SHA256'), 'configured corpus manifest missing')
            file_refs(db, files)
            manifest = dict(format=1, files={})
            with tarfile.open(fileobj=sys.stdout.buffer, mode='w|') as archive:
                def add(name, content):
                    entry = tarfile.TarInfo(name); entry.size = len(content); entry.mode = 0o600
                    archive.addfile(entry, io.BytesIO(content))
                    manifest['files'][name] = dict(size=len(content), sha256=hashlib.sha256(content).hexdigest())
                add('db.json', raw_json(db))
                for name, p in files.items():
                    before = sha(p)
                    content = p.read_bytes()
                    need(hashlib.sha256(content).hexdigest() == before, 'file changed during capture')
                    add(name, content)
                    need(sha(p) == before, 'file changed during capture')
                # detect changes to earlier copied files before publishing final manifest
                need(all(sha(p) == manifest['files'][n]['sha256'] for n, p in files.items()), 'file tree changed during capture')
                entry = tarfile.TarInfo('manifest.json'); content = raw_json(manifest)
                entry.size = len(content); entry.mode = 0o600
                archive.addfile(entry, io.BytesIO(content))
        # READ ONLY commit releases the consistent database snapshot; never writes business data.
    engine.dispose()


def safe_private(path, exists=True):
    path = Path(path).absolute()
    need(path.resolve() == path and not any(p.is_symlink() for p in (path, *path.parents)), 'linked private path')
    need('production' not in path.parts and not path.is_relative_to(REPO), 'protected path')
    check = path if exists else path.parent
    need(check.is_dir() and check.stat().st_uid == os.getuid() and stat.S_IMODE(check.stat().st_mode) == 0o700, 'private owner/mode required')
    if not exists:
        need(not path.exists(), 'destination exists')
    return path


def unpack_bundle(bundle, dest):
    dest = safe_private(dest, exists=False)
    dest.mkdir(mode=0o700)
    seen = {}
    with tarfile.open(bundle, 'r:*') as archive:
        for entry in archive:
            name = entry.name; member_name(name)
            need(entry.isfile() and name not in seen and entry.size <= 1024**3, 'unsafe archive entry')
            p = dest / name; p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with archive.extractfile(entry) as src, p.open('xb') as out:
                shutil.copyfileobj(src, out)
            p.chmod(0o600)
            seen[name] = dict(size=p.stat().st_size, sha256=sha(p))
    manifest = json.loads((dest / 'manifest.json').read_bytes())
    need(manifest['format'] == 1 and manifest['files'] == {k: v for k, v in seen.items() if k != 'manifest.json'}, 'archive inventory mismatch')
    db = json.loads((dest / 'db.json').read_bytes())
    need(db['format'] == 1, 'unknown database snapshot format')
    for t in db['tables'].values():
        need(t['count'] == len(t['rows']) and t['sha256'] == canonical_rows(t['rows']), 'row digest mismatch')
    return db, manifest


def stage(bundle, dest, expected_sha256):
    from sqlalchemy import create_engine
    need(re.fullmatch('[0-9a-f]{64}', expected_sha256) and sha(bundle) == expected_sha256, 'bundle digest mismatch')
    db, manifest = unpack_bundle(bundle, dest)
    dest = Path(dest)
    revision = db['tables']['alembic_version']['rows'][0][0]
    need(re.fullmatch('[0-9a-z_]+', revision) is not None, 'invalid migration revision')
    need(any(re.search(r'^revision\s*=\s*[\'\"]' + re.escape(revision) + r'[\'\"]', p.read_text(), re.M) for p in (REPO / 'services/api/alembic/versions').glob('*.py')), 'unknown migration revision')
    data = dest / 'data'; data.mkdir(mode=0o700, exist_ok=True)
    for name in ROOTS:
        (data / name).mkdir(mode=0o700, exist_ok=True)
    target = data / 'shutong-dev.sqlite3'
    need(not target.exists(), 'database already exists')
    env = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(dest), 'SHUTONG_ENV': 'test',
           'PAGEBOY_HOME': str(dest / 'temporary-home'), 'DATABASE_URL': 'sqlite+pysqlite:///' + str(target),
           'PYTHONPATH': str(REPO / 'services/api'), 'PYTHONDONTWRITEBYTECODE': '1'}
    subprocess.run([sys.executable, '-m', 'alembic', '-c', str(REPO / 'services/api/alembic.ini'), 'upgrade', revision], cwd=REPO / 'services/api', env=env, check=True, stdout=sys.stderr)
    engine = create_engine(env['DATABASE_URL'])
    with engine.connect() as c:
        actual = snapshot(c)
    need(set(actual['tables']) == set(db['tables']), 'unknown or missing table')
    for name, t in db['tables'].items():
        need(actual['tables'][name]['columns'] == t['columns'], 'schema mismatch: ' + name)
    with sqlite3.connect(target) as conn:
        # Isolated unserved new database only. FK cycles are checked after the complete transaction.
        conn.execute('PRAGMA foreign_keys=OFF')
        for name, t in db['tables'].items():
            q = '"' + name.replace('"', '""') + '"'
            conn.execute('DELETE FROM ' + q)
            columns = ','.join('"' + d['name'].replace('"', '""') + '"' for d in t['columns'])
            rows = [[unpack_value(v, d['kind']) for v, d in zip(row, t['columns'])] for row in t['rows']]
            # explicit storage strings avoid defaults and preserve SQL/JSON NULL distinctions
            rows = [[v.isoformat() if isinstance(v, (datetime, date)) else v for v in row] for row in rows]
            conn.executemany('INSERT INTO ' + q + ' (' + columns + ') VALUES (' + ','.join('?' for _ in t['columns']) + ')', rows)
        need(not conn.execute('PRAGMA foreign_key_check').fetchall(), 'foreign key violations')
        need(conn.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'SQLite integrity failure')
    with engine.connect() as conn:
        got = snapshot(conn)
    engine.dispose()
    need(all(got['tables'][name]['sha256'] == t['sha256'] for name, t in db['tables'].items()), 'roundtrip row mismatch')
    file_refs(db, data)
    bank = data / 'exam_bank_2018_2025/manifest.json'
    if bank.exists():
        shutil.copyfile(bank, dest / 'production-exam-bank-manifest.json')
        m = json.loads(bank.read_bytes()); m['environment'] = 'development'
        bank.write_bytes(raw_json(m)); bank.chmod(0o600)
    target.chmod(0o600)
    (dest / 'READY.json').write_bytes(raw_json(dict(format=1, bundle_sha256=expected_sha256, revision=revision,
        table_digests={n: t['sha256'] for n, t in db['tables'].items()},
        files={str(p.relative_to(data)): sha(p) for p in data.rglob('*') if p.is_file()})))
    (dest / 'READY.json').chmod(0o600)
    print('STAGE_READY')


def stopped():
    for port in (8000, 5173):
        with socket.socket() as s:
            need(s.connect_ex(('127.0.0.1', port)) != 0, 'development service still running')
    need(not (DEV / 'run/dev_env.json').exists(), 'development PID record exists; verify and stop services')


def dev_guard():
    safe_private(DEV)
    need(json.loads((DEV / 'home.json').read_text()) == dict(format_version=1, workspace_id='pageboy-development', environment='development'), 'development identity mismatch')
    stopped()


def install(stage_dir):
    dev_guard()
    stage_dir = safe_private(stage_dir)
    data = stage_dir / 'data'
    need(data.is_dir() and data.resolve() == data, 'invalid staged data')
    ready = json.loads((stage_dir / 'READY.json').read_bytes())
    need(ready['files'] == {str(p.relative_to(data)): sha(p) for p in data.rglob('*') if p.is_file() and not p.is_symlink()}, 'staged files changed')
    need(not any(p.is_symlink() for p in data.rglob('*')), 'staged symlink')
    env_file = DEV / 'env/dev.env'
    need(env_file.is_file() and not env_file.is_symlink(), 'missing private developer config')
    old_env = env_file.read_bytes()
    bank = data / 'exam_bank_2018_2025/manifest.json'
    updates = {'DATABASE_URL': 'sqlite+pysqlite:///' + str(DEV / 'data/shutong-dev.sqlite3'),
               'SHUTONG_PRIVATE_DIR': str(DEV / 'data/attachments'),
               'SHUTONG_SCHOOL_EXAMS_DIR': str(DEV / 'data/school-exams'),
               'SHUTONG_STANDARDS_DIR': str(DEV / 'data/curriculum_standards'),
               'SHUTONG_EXAM_BANK_DIR': str(DEV / 'data/exam_bank_2018_2025'),
               'SHUTONG_EXAM_BANK_MANIFEST_SHA256': sha(bank) if bank.exists() else '',
               'SHUTONG_ENV': 'development'}
    lines = [line for line in old_env.decode().splitlines() if line.split('=', 1)[0].strip() not in updates]
    new_env = ('\n'.join(lines + [k + '=' + v for k, v in updates.items()]) + '\n').encode()
    backup = DEV / ('refresh-backup-' + uuid.uuid4().hex)
    backup.mkdir(mode=0o700)
    (backup / 'dev.env').write_bytes(old_env); (backup / 'dev.env').chmod(0o600)
    (backup / 'identity.json').write_bytes(raw_json({'format': 1, 'development': str(DEV)}))
    try:
        (DEV / 'data').rename(backup / 'data')
        (backup / 'data-sha256.json').write_bytes(raw_json({str(p.relative_to(backup / 'data')): sha(p) for p in (backup / 'data').rglob('*') if p.is_file()}))
        shutil.copytree(data, DEV / 'data')
        env_file.write_bytes(new_env); env_file.chmod(0o600)
    except BaseException:
        if (backup / 'data').exists():
            if (DEV / 'data').exists():
                (DEV / 'data').rename(backup / 'failed-new-data')
            (backup / 'data').rename(DEV / 'data')
            env_file.write_bytes(old_env); env_file.chmod(0o600)
        raise
    print('INSTALLED; rollback backup: ' + str(backup))


def rollback(backup):
    dev_guard()
    backup = safe_private(backup)
    need(backup.parent == DEV and backup.name.startswith('refresh-backup-'), 'invalid backup identity')
    need(json.loads((backup / 'identity.json').read_bytes()) == {'format': 1, 'development': str(DEV)}, 'backup identity mismatch')
    need((backup / 'data').is_dir() and not (backup / 'data').is_symlink(), 'missing rollback data')
    need(json.loads((backup / 'data-sha256.json').read_bytes()) == {str(p.relative_to(backup / 'data')): sha(p) for p in (backup / 'data').rglob('*') if p.is_file()}, 'rollback files changed')
    need(not any(p.is_symlink() for p in (backup / 'data').rglob('*')), 'rollback symlink')
    active_env = (DEV / 'env/dev.env').read_bytes()
    saved = backup / ('replaced-data-' + uuid.uuid4().hex)
    (DEV / 'data').rename(saved)
    try:
        (backup / 'data').rename(DEV / 'data')
        (DEV / 'env/dev.env').write_bytes((backup / 'dev.env').read_bytes())
        (DEV / 'env/dev.env').chmod(0o600)
    except BaseException:
        if (DEV / 'data').exists():
            (DEV / 'data').rename(backup / 'data')
        saved.rename(DEV / 'data')
        (DEV / 'env/dev.env').write_bytes(active_env)
        (DEV / 'env/dev.env').chmod(0o600)
        raise
    print('ROLLED_BACK')


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('export')
    p = commands.add_parser('stage'); p.add_argument('bundle', type=Path); p.add_argument('dest', type=Path); p.add_argument('--sha256', required=True)
    for name in ('install', 'rollback'):
        p = commands.add_parser(name); p.add_argument('path', type=Path); p.add_argument('--apply', action='store_true', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'export': export()
        elif args.command == 'stage': stage(args.bundle, args.dest, args.sha256)
        elif args.command == 'install': install(args.path)
        else: rollback(args.path)
    except Exception as exc:
        # Never print DSNs, SQL parameters, private rows or secrets from exception messages.
        print('REFRESH_FAILED: ' + (str(exc) if isinstance(exc, ValueError) and str(exc).startswith('REFUSED:') else type(exc).__name__), file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
