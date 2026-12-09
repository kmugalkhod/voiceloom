"""QA (story S-1, T-1 and T-3): edge and adversarial cases beyond the developer's tests."""

from __future__ import annotations

import os
import sqlite3
import stat
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from voiceloom.api.app import create_app
from voiceloom.config import Settings, data_dir
from voiceloom.ids import is_valid_id, new_id
from voiceloom.store.schema import apply_schema

BASE = "http://127.0.0.1:7860"


class _Store:
    def __init__(self, worker=None):
        self.worker = worker

    def worker_status(self):
        return self.worker


class _Queue:
    def depth(self) -> int:
        return 3


def _client(settings, worker=None, static_dir=None) -> TestClient:
    app = create_app(settings, _Store(worker), object(), _Queue(), static_dir=static_dir)

    @app.api_route("/api/_echo", methods=["POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def echo(body: dict | None = None) -> dict:
        return body or {}

    return TestClient(app, base_url=BASE)


# ---------- T-1: settings, data dir, ids, schema ----------


def test_invalid_port_env_rejected(monkeypatch, tmp_path):
    monkeypatch.setenv("VOICELOOM_PORT", "not-a-port")
    with pytest.raises(ValidationError):
        Settings(data=tmp_path)


def test_data_dir_tightens_existing_loose_dir_and_is_idempotent(tmp_path):
    root = tmp_path / "loose"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)
    s = Settings(data=root)
    data_dir(s)
    data_dir(s)  # repeat is fine
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    for sub in ("blobs", "run", "logs"):
        assert (root / sub).is_dir()
        assert stat.S_IMODE((root / sub).stat().st_mode) & 0o077 == 0


def test_new_id_unique_and_sortable():
    ids = [new_id() for _ in range(2000)]
    assert len(set(ids)) == len(ids)
    assert all(is_valid_id(i) for i in ids)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        " " + "01ARZ3NDEKTSV4RRFFQ69G5FAV",
        "01ARZ3NDEKTSV4RRFFQ69G5FAV\n",
        "81ARZ3NDEKTSV4RRFFQ69G5FAV",  # overflows 128 bits
        "01ARZ3NDEKTSV4RRFFQ69G5FAI",  # I is not Crockford base32
        "01ARZ3NDEKTSV4RRFFQ69G5FA",  # 25 chars
        "../../etc/passwd",
        "01ARZ3NDEKTSV4RRFFQ69G5FAV'; DROP TABLE voices;--",
        None,
        123,
        b"01ARZ3NDEKTSV4RRFFQ69G5FAV",
    ],
)
def test_is_valid_id_rejects_adversarial(bad):
    assert not is_valid_id(bad)


def test_schema_idempotent_and_constraints_enforced():
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys = ON")
    apply_schema(conn)
    apply_schema(conn)  # second apply is a no-op
    now = "2026-12-10T00:00:00+00:00"
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO voices (id, name, kind, engine, created_at) VALUES ('a','n','bogus','e',?)", (now,)
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute("INSERT INTO worker_status (singleton, worker_id, last_seen) VALUES (2, 'w', ?)", (now,))
    conn.execute(
        "INSERT INTO generations (id, voice_id, text, status, created_at, updated_at)"
        " VALUES ('g','v','t','queued',?,?)",
        (now, now),
    )
    conn.execute(
        "INSERT INTO segments (id, generation_id, idx, text, status, updated_at)"
        " VALUES ('s','g',1.0,'t','queued',?)",
        (now,),
    )
    conn.execute("DELETE FROM generations WHERE id='g'")
    assert conn.execute("SELECT count(*) FROM segments").fetchone()[0] == 0


# ---------- T-3: host, origin, content type ----------


@pytest.mark.parametrize("host", ["evil.com", "127.0.0.1.evil.com", "localhost.evil.com", "evil.com:7860"])
def test_bad_hosts_400_on_get_and_post(settings, host):
    c = _client(settings)
    assert c.get("/api/health", headers={"Host": host}).status_code == 400
    assert c.post("/api/_echo", json={}, headers={"Host": host}).status_code == 400


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    "origin",
    ["http://evil.com", "null", "http://127.0.0.1:9999", "http://127.0.0.1:7860.evil.com", "file://"],
)
def test_foreign_origin_refused_on_every_state_changing_method(settings, method, origin):
    c = _client(settings)
    r = c.request(method, "/api/_echo", json={"a": 1}, headers={"Origin": origin})
    assert r.status_code == 403
    assert r.json()["error"]["code"] == "forbidden_origin"


def test_origin_check_beats_content_type_check(settings):
    # A cross-site "simple" form POST (text/plain) must be refused as cross-origin, not just as 415.
    c = _client(settings)
    r = c.post(
        "/api/_echo",
        content=b'{"a":1}',
        headers={"Origin": "http://evil.com", "Content-Type": "text/plain"},
    )
    assert r.status_code == 403


def test_same_origin_with_trailing_slash_and_case_allowed(settings):
    c = _client(settings)
    r = c.post("/api/_echo", json={"a": 1}, headers={"Origin": "HTTP://127.0.0.1:7860/"})
    assert r.status_code == 200
    assert r.json() == {"a": 1}


@pytest.mark.parametrize(
    "ctype",
    ["text/plain", "application/x-www-form-urlencoded", "application/jsonp", "", "multipart/form-data"],
)
def test_non_json_content_types_415_shape(settings, ctype):
    c = _client(settings)
    headers = {"Content-Type": ctype} if ctype else {}
    r = c.post("/api/_echo", content=b'{"a":1}', headers=headers)
    assert r.status_code == 415
    err = r.json()["error"]
    assert err["code"] == "unsupported_media_type"
    assert err["details"] == {"expected": "application/json"}


def test_json_with_charset_and_uppercase_accepted(settings):
    c = _client(settings)
    for ctype in ("application/json; charset=utf-8", "Application/JSON"):
        r = c.post("/api/_echo", content=b'{"a":1}', headers={"Content-Type": ctype})
        assert r.status_code == 200, ctype


def test_chunked_body_without_content_type_415(settings):
    c = _client(settings)

    def gen():
        yield b'{"a":1}'

    r = c.post("/api/_echo", content=gen())
    assert r.status_code == 415


def test_malformed_json_gets_422_shape(settings):
    c = _client(settings)
    r = c.post("/api/_echo", content=b"{not json", headers={"Content-Type": "application/json"})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_voices_upload_endpoint_expects_multipart(settings):
    c = _client(settings)
    for path in ("/api/voices", "/api/voices/"):
        r = c.post(path, json={"name": "x"})
        assert r.status_code == 415, path
        assert r.json()["error"]["details"] == {"expected": "multipart/form-data"}


def test_unknown_method_on_api_gets_shape(settings):
    c = _client(settings)
    r = c.get("/api/_echo")
    assert r.status_code == 405
    assert r.json()["error"]["code"] == "method_not_allowed"


# ---------- T-3: health ----------


@pytest.mark.parametrize("last_seen", ["garbage", "", None, 12345])
def test_health_bad_heartbeat_value_is_offline_not_500(settings, last_seen):
    c = _client(settings, worker={"last_seen": last_seen, "loaded_engine": "fake", "state": "idle"})
    r = c.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["api"] == "ok"
    assert body["worker"]["status"] == "offline"
    assert body["loaded_engine"] is None
    assert body["queue_depth"] == 3


def test_health_naive_timestamp_treated_as_utc(settings):
    naive = datetime.now(UTC).replace(tzinfo=None).isoformat()
    c = _client(settings, worker={"last_seen": naive, "loaded_engine": "fake", "state": "idle"})
    body = c.get("/api/health").json()
    assert body["worker"]["status"] == "online"
    assert body["loaded_engine"] == "fake"


def test_health_stale_just_past_threshold_offline(settings):
    stale = (datetime.now(UTC) - timedelta(seconds=settings.worker_alive_s + 1)).isoformat()
    c = _client(settings, worker={"last_seen": stale, "loaded_engine": "fake", "state": "generating"})
    body = c.get("/api/health").json()
    assert body["worker"]["status"] == "offline"
    assert body["worker"]["state"] is None


def test_health_repeat_calls_stable(settings):
    c = _client(settings)
    bodies = [c.get("/api/health").json() for _ in range(5)]
    assert all(b["api"] == "ok" for b in bodies)


def test_openapi_and_docs_served(settings):
    c = _client(settings)
    assert c.get("/api/docs").status_code == 200
    assert c.get("/api/openapi.json").json()["info"]["title"] == "Voiceloom"


# ---------- T-3: SPA fallback ----------


@pytest.fixture
def dist(tmp_path):
    d = tmp_path / "dist"
    (d / "assets").mkdir(parents=True)
    (d / "index.html").write_text("<html>VOICELOOM_UI</html>")
    (d / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("TOP_SECRET")
    return d


def test_spa_fallback_edges(settings, dist):
    c = _client(settings, static_dir=dist)
    assert "VOICELOOM_UI" in c.get("/").text
    assert "VOICELOOM_UI" in c.get("/history/01ARZ3NDEKTSV4RRFFQ69G5FAV").text
    assert c.get("/assets/app.js").text == "console.log(1)"
    # /api paths never fall back to the UI
    for path in ("/api", "/api/", "/api/nope", "/api/nope/deeper"):
        r = c.get(path)
        assert r.status_code == 404, path
        assert r.json()["error"]["code"] == "not_found", path
    # A POST to a UI path is not answered with index.html
    r = c.post("/history", json={})
    assert "VOICELOOM_UI" not in r.text
    assert r.status_code in (404, 405)


@pytest.mark.parametrize("path", ["/../secret.txt", "/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt"])
def test_spa_no_path_traversal(settings, dist, path):
    c = _client(settings, static_dir=dist)
    r = c.get(path)
    assert "TOP_SECRET" not in r.text
