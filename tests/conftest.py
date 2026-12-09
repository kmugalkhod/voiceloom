"""Shared fixtures. Concrete backends are imported lazily, so tests that use stubs never need them."""

from __future__ import annotations

import pytest

from voiceloom.config import Settings, data_dir


@pytest.fixture
def settings(tmp_path, monkeypatch) -> Settings:
    for var in ("VOICELOOM_HOST", "VOICELOOM_PORT", "VOICELOOM_ALLOWED_HOSTS"):
        monkeypatch.delenv(var, raising=False)
    s = Settings(data=tmp_path / "data", engines="fake", stock_engine="fake", clone_engine="fake")
    data_dir(s)
    return s


@pytest.fixture
def store(settings):
    from voiceloom.store.sqlite import SqliteMetadataStore

    s = SqliteMetadataStore(settings.db_path)
    s.init_schema()
    yield s
    s.close()


@pytest.fixture
def blobs(settings):
    from voiceloom.store.blobs import LocalBlobStore

    return LocalBlobStore(settings.blobs_dir)


@pytest.fixture
def queue(store):
    from voiceloom.queue.sqlite import SqliteJobQueue

    return SqliteJobQueue(store)


@pytest.fixture
def app(settings, store, blobs, queue):
    from voiceloom.api.app import create_app

    return create_app(settings, store, blobs, queue)


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient

    with TestClient(app, base_url="http://127.0.0.1:7860") as c:
        yield c
