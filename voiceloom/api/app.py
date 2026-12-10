"""create_app(): error handlers, security middleware, health, routers and the UI."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Receive, Scope, Send

from voiceloom import __version__
from voiceloom.api import (
    get_queue,
    get_settings,
    get_store,
    routes_exports,
    routes_generations,
    routes_segments,
    routes_voices,
    sse,
)
from voiceloom.config import Settings
from voiceloom.errors import HTTP_CODES, AppError, error_body, error_response
from voiceloom.queue import JobQueue
from voiceloom.store import BlobStore, MetadataStore

DEFAULT_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Endpoints that take multipart uploads instead of JSON: (method, path).
MULTIPART_ENDPOINTS = frozenset({("POST", "/api/voices")})
# The Vite dev server proxies /api to us; its pages are a trusted origin only when VOICELOOM_DEV_ORIGINS is on
# (voiceloom.devserver turns it on; start.sh and `python -m voiceloom.api` leave it off).
DEV_ORIGINS = ("http://localhost:5173", "http://127.0.0.1:5173")


class SecurityMiddleware:
    """Origin check on state-changing requests and JSON content-type enforcement (ARCHITECTURE Security)."""

    def __init__(self, app: ASGIApp, *, trust_dev_origins: bool = False) -> None:
        self.app = app
        self.trust_dev_origins = trust_dev_origins

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in STATE_CHANGING:
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        origin = headers.get("origin")
        if origin is not None and not self._origin_ok(origin, headers.get("host", "")):
            await error_response(403, "forbidden_origin", "Cross-origin request refused.")(scope, receive, send)
            return
        path = scope["path"]
        if path.startswith("/api/") and self._has_body(headers):
            ctype = headers.get("content-type", "").split(";")[0].strip().lower()
            wanted = (
                "multipart/form-data"
                if (scope["method"], path.rstrip("/")) in MULTIPART_ENDPOINTS
                else "application/json"
            )
            if ctype != wanted:
                resp = error_response(
                    415, "unsupported_media_type", f"Content-Type must be {wanted}.", {"expected": wanted}
                )
                await resp(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def _origin_ok(self, origin: str, host: str) -> bool:
        origin = origin.rstrip("/").lower()
        if self.trust_dev_origins and origin in DEV_ORIGINS:
            return True
        return bool(host) and origin in {f"http://{host.lower()}", f"https://{host.lower()}"}

    @staticmethod
    def _has_body(headers: dict[str, str]) -> bool:
        if "transfer-encoding" in headers:
            return True
        try:
            return int(headers.get("content-length", "0") or 0) > 0
        except ValueError:
            return True


class SPAStaticFiles(StaticFiles):
    """Serves the built UI; unknown non-/api paths fall back to index.html for client routing.

    It is not mounted as a route: the 404 handler calls it, so it can never shadow an API route,
    including routers added after create_app().
    """

    async def get_response(self, path: str, scope: Scope) -> Any:
        if path == "api" or path.startswith("api/"):
            raise StarletteHTTPException(status_code=404)
        try:
            return await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404:
                raise
            return await super().get_response("index.html", scope)


def _parse_ts(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        ts = value
    elif isinstance(value, str) and value:
        try:
            ts = datetime.fromisoformat(value)
        except ValueError:
            return None
    else:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return error_response(exc.status, exc.code, exc.message, exc.details)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> Any:
        ui: SPAStaticFiles | None = getattr(request.app.state, "ui", None)
        if (
            exc.status_code == 404
            and ui is not None
            and request.method in ("GET", "HEAD")
            and not (request.url.path == "/api" or request.url.path.startswith("/api/"))
        ):
            try:
                return await ui.get_response(request.url.path.lstrip("/"), request.scope)
            except StarletteHTTPException:
                pass
        code = HTTP_CODES.get(exc.status_code, "http_error")
        message = exc.detail if isinstance(exc.detail, str) else code.replace("_", " ")
        return JSONResponse(error_body(code, message), status_code=exc.status_code, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"loc": list(e.get("loc", ())), "msg": e.get("msg", "")} for e in exc.errors()]
        return error_response(422, "validation_error", "The request is not valid.", details)


def create_app(
    settings: Settings,
    store: MetadataStore,
    blobs: BlobStore,
    queue: JobQueue,
    *,
    static_dir: Path | None = None,
) -> FastAPI:
    app = FastAPI(
        title="Voiceloom",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = settings
    app.state.store = store
    app.state.blobs = blobs
    app.state.queue = queue

    _install_error_handlers(app)
    # Added last = runs first: the host check precedes the origin and content-type checks.
    app.add_middleware(SecurityMiddleware, trust_dev_origins=settings.dev_origins)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_host_list)

    @app.get("/api/health", tags=["health"])
    def health(
        cfg: Settings = Depends(get_settings),
        meta: MetadataStore = Depends(get_store),
        jobs: JobQueue = Depends(get_queue),
    ) -> dict[str, Any]:
        row = meta.worker_status() or {}
        last_seen = _parse_ts(row.get("last_seen"))
        age = (datetime.now(UTC) - last_seen).total_seconds() if last_seen else None
        alive = age is not None and age <= cfg.worker_alive_s
        disk = shutil.disk_usage(cfg.data if cfg.data.exists() else Path.home())
        free_gb = round(disk.free / 1e9, 2)
        return {
            "api": "ok",
            "version": __version__,
            "worker": {
                "alive": alive,
                "status": "online" if alive else "offline",
                "last_seen": last_seen.isoformat() if last_seen else None,
                "state": row.get("state") if alive else None,
                "current_job_id": row.get("current_job_id") if alive else None,
            },
            "loaded_engine": row.get("loaded_engine") if alive else None,
            "queue_depth": jobs.depth(),
            "disk_free_gb": free_gb,
            "disk_low": free_gb < cfg.min_free_gb,
        }

    for module in (routes_voices, routes_generations, routes_segments, routes_exports, sse):
        app.include_router(module.router)

    dist = static_dir if static_dir is not None else DEFAULT_DIST
    app.state.ui = SPAStaticFiles(directory=dist, html=True) if (dist / "index.html").is_file() else None

    return app
