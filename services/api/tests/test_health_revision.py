"""ST-017 部署身份：/health/live 如实报告构建标识（未设置即 dev，不虚构版本号）。"""


def test_health_live_defaults_to_dev(client):
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json()["status"] == "alive"
    assert r.json()["app_revision"] == "dev"


def test_health_live_reports_build_revision(client, monkeypatch):
    monkeypatch.setenv("SHUTONG_APP_REVISION", "drill-b")
    r = client.get("/health/live")
    assert r.status_code == 200
    assert r.json()["app_revision"] == "drill-b"


def test_health_live_env_defaults_to_dev(client):
    assert client.get("/health/live").json()["env"] == "dev"


def test_health_live_reports_env(client, monkeypatch):
    monkeypatch.setenv("SHUTONG_ENV", "prod")
    assert client.get("/health/live").json()["env"] == "prod"
