"""App shell security: host allowlist, origin check, JSON content type, health, SPA fallback (AC-15)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from voiceloom.api.app import create_app
from voiceloom.config import Settings
from voiceloom.errors import AppError


class StubStore:
    def __init__(self, worker: dict | None = None) -> None:
        self.worker = worker

    def worker_status(self):
        return self.worker


class StubQueue:
    def __init__(self, depth: int = 0) -> None:
        self._depth = depth

    def depth(self) -> int:
        return self._depth


def make_client(settings: Settings, worker=None, depth=0, static_dir=None) -> TestClient:
    app = create_app(settings, StubStore(worker), object(), StubQueue(depth), static_dir=static_dir)

    @app.post("/api/_echo")
    def echo(body: dict) -> dict:
        return body

    @app.get("/api/_boom")
    def boom() -> None:
        raise AppError("voice_not_ready", "The voice is still preparing.", 409, {"voice_id": "x"})

    return TestClient(app, base_url="http://127.0.0.1:7860")


@pytest.fixture
def stub_client(settings):
    return make_client(settings)


def test_default_bind_loopback(monkeypatch, tmp_path):
    monkeypatch.delenv("VOICELOOM_HOST", raising=False)
    s = Settings(data=tmp_path)
    assert s.host == "127.0.0.1"
    assert s.is_loopback
    assert not Settings(data=tmp_path, host="0.0.0.0").is_loopback


def test_bad_host_400(stub_client):
    assert stub_client.get("/api/health", headers={"Host": "evil.com"}).status_code == 400
    assert stub_client.get("/api/health", headers={"Host": "localhost:7860"}).status_code == 200


def test_allowed_hosts_extend_allowlist(settings):
    c = make_client(settings.model_copy(update={"allowed_hosts": "studio.lan"}))
    assert c.get("/api/health", headers={"Host": "studio.lan"}).status_code == 200


def test_foreign_origin_post_403(stub_client):
    r = stub_client.post("/api/_echo", json={"a": 1}, headers={"Origin": "http://evil.com"})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden_origin"


def test_same_origin_and_no_origin_post_allowed(stub_client):
    assert stub_client.post("/api/_echo", json={"a": 1}).json() == {"a": 1}
    r = stub_client.post("/api/_echo", json={"a": 2}, headers={"Origin": "http://127.0.0.1:7860"})
    assert r.status_code == 200


def test_vite_dev_origin_trusted_only_with_the_dev_flag(settings):
    vite = {"Origin": "http://localhost:5173"}
    assert make_client(settings).post("/api/_echo", json={"a": 1}, headers=vite).status_code == 403
    dev = make_client(settings.model_copy(update={"dev_origins": True}))
    assert dev.post("/api/_echo", json={"a": 1}, headers=vite).status_code == 200
    assert dev.post("/api/_echo", json={"a": 1}, headers={"Origin": "http://evil.com"}).status_code == 403


def test_foreign_origin_get_not_blocked(stub_client):
    assert stub_client.get("/api/health", headers={"Origin": "http://evil.com"}).status_code == 200


def test_non_json_body_415(stub_client):
    r = stub_client.post("/api/_echo", content=b"a=1", headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 415
    err = r.json()["error"]
    assert err["code"] == "unsupported_media_type"
    assert "message" in err
    r = stub_client.post("/api/_echo", content=b'{"a":1}', headers={"Content-Type": "text/plain"})
    assert r.status_code == 415


def test_app_error_shape(stub_client):
    r = stub_client.get("/api/_boom")
    assert r.status_code == 409
    assert r.json() == {
        "error": {
            "code": "voice_not_ready",
            "message": "The voice is still preparing.",
            "details": {"voice_id": "x"},
        }
    }


def test_unknown_api_path_404_shape(stub_client):
    r = stub_client.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_validation_error_shape(stub_client):
    r = stub_client.post("/api/_echo", content=b"[1]", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_health_worker_offline_when_stale(settings):
    stale = (datetime.now(UTC) - timedelta(seconds=60)).isoformat()
    c = make_client(settings, worker={"last_seen": stale, "state": "idle", "loaded_engine": "kokoro"}, depth=3)
    body = c.get("/api/health").json()
    assert body["api"] == "ok"
    assert body["worker"]["alive"] is False
    assert body["worker"]["status"] == "offline"
    assert body["loaded_engine"] is None
    assert body["queue_depth"] == 3
    assert "disk_free_gb" in body


def test_health_worker_offline_when_never_seen(stub_client):
    body = stub_client.get("/api/health").json()
    assert body["worker"] == {
        "alive": False,
        "status": "offline",
        "last_seen": None,
        "state": None,
        "current_job_id": None,
    }


def test_health_worker_alive_reports_engine(settings):
    fresh = datetime.now(UTC).isoformat()
    c = make_client(settings, worker={"last_seen": fresh, "state": "generating", "loaded_engine": "fake"})
    body = c.get("/api/health").json()
    assert body["worker"]["alive"] is True
    assert body["worker"]["state"] == "generating"
    assert body["loaded_engine"] == "fake"


def test_docs_served(stub_client):
    assert stub_client.get("/api/docs").status_code == 200
    assert stub_client.get("/api/openapi.json").json()["info"]["title"] == "Voiceloom"


def test_spa_fallback_when_dist_exists(settings, tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>voiceloom</html>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    c = make_client(settings, static_dir=dist)
    assert c.get("/").text == "<html>voiceloom</html>"
    assert c.get("/history/01ABC").text == "<html>voiceloom</html>"
    assert c.get("/assets/app.js").text == "console.log(1)"
    r = c.get("/api/nope")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_no_ui_mount_without_dist(settings, tmp_path):
    c = make_client(settings, static_dir=tmp_path / "missing")
    assert c.get("/").status_code == 404
