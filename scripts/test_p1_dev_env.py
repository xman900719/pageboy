"""P1 isolation regression checks; all configuration is temporary, no real data."""
import importlib.util
from pathlib import Path

import pytest


@pytest.fixture
def dev_module(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location('p1_dev_env', Path(__file__).with_name('run_dev_env.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    home = tmp_path / 'development'
    home.mkdir()
    monkeypatch.setattr(module, 'PAGEBOY_HOME', tmp_path)
    monkeypatch.setattr(module, 'DEV_HOME', home)
    monkeypatch.setattr(module, 'DEV_ENV_DIR', home / 'env')
    monkeypatch.setattr(module, 'DEV_ENV_FILE', home / 'env/dev.env')
    monkeypatch.setattr(module, 'WEB_DEV_ENV_FILE', tmp_path / 'web.env')
    return module


def test_explicit_temporary_database_persists_without_seeding(dev_module, tmp_path, monkeypatch):
    url = f'sqlite+pysqlite:///{tmp_path}/empty.sqlite3'
    monkeypatch.setenv('SHUTONG_DEV_DATABASE_URL', url)
    values = dev_module.ensure_dev_env()
    assert values['DATABASE_URL'] == url
    assert not (tmp_path / 'empty.sqlite3').exists()
    assert values['SHUTONG_STUDENT_TOKEN'] != values['SHUTONG_ADMIN_TOKEN']
    assert dev_module.parse_env_file(dev_module.DEV_ENV_FILE)['DATABASE_URL'] == url


@pytest.mark.parametrize('url', ['postgresql://localhost/private', 'sqlite+pysqlite:////var/lib/private.sqlite3', 'sqlite+pysqlite:///relative.sqlite3'])
def test_reject_non_temporary_database(dev_module, monkeypatch, url):
    monkeypatch.setenv('SHUTONG_DEV_DATABASE_URL', url)
    with pytest.raises(RuntimeError):
        dev_module.ensure_dev_env()
    assert not dev_module.DEV_ENV_FILE.exists()


def test_reject_temporary_symlink_to_external_directory(dev_module, tmp_path, monkeypatch):
    (tmp_path / 'outside').symlink_to('/var/lib', target_is_directory=True)
    monkeypatch.setenv('SHUTONG_DEV_DATABASE_URL', f'sqlite+pysqlite:///{tmp_path}/outside/private.sqlite3')
    with pytest.raises(RuntimeError):
        dev_module.ensure_dev_env()


@pytest.mark.parametrize('ports,reason', [({'E2E_WEB_PORT': '0'}, '无效测试端口'), ({'E2E_WEB_PORT': '5182', 'E2E_API_PORT': '5182', 'E2E_MOCK_AI_PORT': '18776'}, '测试端口必须互不相同')])
def test_acceptance_rejects_unsafe_ports_before_snapshot(ports, reason):
    import os
    import subprocess
    import sys
    repo = Path(__file__).resolve().parent.parent
    env = dict(os.environ, PY_CMD=sys.executable, **ports)
    result = subprocess.run(['node', 'acceptance/run.mjs', '--candidate-snapshot'], cwd=repo / 'apps/web', env=env, text=True, capture_output=True)
    assert result.returncode == 2
    assert reason in result.stderr
    assert 'ACCEPTANCE_RUN_DIR=' not in result.stdout
