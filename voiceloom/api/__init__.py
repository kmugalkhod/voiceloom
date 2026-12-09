"""REST API. Dependency helpers read the backends create_app() put on app.state."""

from __future__ import annotations

from fastapi import Request

from voiceloom.config import Settings
from voiceloom.queue import JobQueue
from voiceloom.store import BlobStore, MetadataStore


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_store(request: Request) -> MetadataStore:
    return request.app.state.store


def get_blobs(request: Request) -> BlobStore:
    return request.app.state.blobs


def get_queue(request: Request) -> JobQueue:
    return request.app.state.queue
