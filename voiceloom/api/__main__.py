"""Run the API: `python -m voiceloom.api` (start.sh launches it this way).

Binds to VOICELOOM_HOST (127.0.0.1 by default) and VOICELOOM_PORT. Any other host gets a loud warning,
because the API has no authentication (NFR-5). The API never loads a model; the worker does (ADR-0001).
"""

from __future__ import annotations

import logging

from voiceloom.config import Settings, data_dir

log = logging.getLogger("voiceloom.api")


def bind_warning(settings: Settings) -> str | None:
    """The warning to print when the API would listen beyond this Mac, else None."""
    if settings.is_loopback:
        return None
    return (
        f"VOICELOOM_HOST={settings.host}: the API is reachable from other machines and has no "
        "authentication. Anyone who can reach this port can use your voices. Use 127.0.0.1 unless you "
        "are behind a trusted network or proxy."
    )


def uvicorn_options(settings: Settings) -> dict[str, object]:
    """How uvicorn serves the API. No access log: request lines carry query strings, and History search `q`
    is the user's own script text."""
    return {
        "host": settings.host,
        "port": settings.port,
        "log_level": settings.log_level.lower(),
        "access_log": False,
    }


def build_app(settings: Settings):
    """The FastAPI app on the real backends (SQLite metadata and queue, local blob files)."""
    from voiceloom.api.app import create_app
    from voiceloom.queue.sqlite import SqliteJobQueue
    from voiceloom.store.blobs import LocalBlobStore
    from voiceloom.store.sqlite import SqliteMetadataStore

    data_dir(settings)
    store = SqliteMetadataStore(settings.db_path)
    store.init_schema()
    blobs = LocalBlobStore(settings.blobs_dir)
    queue = SqliteJobQueue(store)
    return create_app(settings, store, blobs, queue)


def main() -> None:
    import uvicorn

    settings = Settings()
    logging.basicConfig(level=settings.log_level.upper(), format="%(levelname)s %(name)s: %(message)s")
    warning = bind_warning(settings)
    if warning:
        log.warning(warning)
    app = build_app(settings)
    log.info("Voiceloom API on http://%s:%s (data in %s)", settings.host, settings.port, settings.data)
    uvicorn.run(app, **uvicorn_options(settings))


if __name__ == "__main__":
    main()
