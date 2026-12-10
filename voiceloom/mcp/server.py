"""The six FR-18 tools over the REST API. Never loads a model; only talks HTTP to VOICELOOM_URL.

generate_speech(wait=True) follows the generation's SSE stream until it ends (falling back to polling),
then exports WAV, MP3 and timings and returns their absolute paths.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import time
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from voiceloom.config import Settings
from voiceloom.ids import is_valid_id

TERMINAL = frozenset({"done", "partial", "failed", "cancelled"})
EXPORT_FORMATS = ("wav", "mp3", "json", "srt")
POLL_S = 1.0


class VoiceloomDown(ToolError):
    pass


def not_running_message(url: str) -> str:
    return (
        f"Voiceloom is not running at {url}. Start it with ./start.sh in the voiceloom folder "
        "(or set VOICELOOM_URL), then try again."
    )


def check_id(value: Any, name: str = "id") -> str:
    """Every id a tool puts in a URL or a file path must be a ULID: no `/`, `..`, `?` or `#` gets through."""
    if not is_valid_id(value):
        raise ToolError(f"{name} must be a Voiceloom id (26-character ULID), got {value!r}.")
    return str(value)


def _inside(path: Path, root: Path) -> bool:
    return path.is_relative_to(root.resolve())


def _export_key(generation_id: str, fmt: str) -> str:
    return f"exports/{generation_id}/narration.{fmt}"


class VoiceloomAPI:
    """Async REST client. `transport` lets tests plug in an httpx.MockTransport."""

    def __init__(self, settings: Settings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self.url = settings.url.rstrip("/")
        self._transport = transport

    def client(self, timeout: float | None = 30.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.url, transport=self._transport, timeout=timeout)

    async def request(self, method: str, path: str, **kw: Any) -> Any:
        try:
            async with self.client() as c:
                resp = await c.request(method, path, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise VoiceloomDown(not_running_message(self.url)) from exc
        except httpx.HTTPError as exc:
            raise ToolError(f"Talking to Voiceloom failed: {exc}") from exc
        if resp.status_code >= 400:
            raise ToolError(self._error_text(resp))
        if resp.status_code == 204 or not resp.content:
            return None
        return resp.json()

    @staticmethod
    def _error_text(resp: httpx.Response) -> str:
        try:
            err = resp.json()["error"]
        except (ValueError, KeyError, TypeError):
            return f"Voiceloom returned HTTP {resp.status_code}."
        text = f"{err.get('message', 'Request failed.')} ({err.get('code', resp.status_code)})"
        details = err.get("details")
        if details:
            text += f" Details: {json.dumps(details)}"
        return text

    # -- higher level -----------------------------------------------------------------------------
    async def resolve_voice(self, voice: str) -> dict[str, Any]:
        voices = await self.request("GET", "/api/voices")
        items = voices["items"] if isinstance(voices, dict) else voices
        wanted = voice.strip().lower()
        for v in items:
            if v["id"] == voice or v["id"].lower() == wanted:
                return v
        matches = [v for v in items if v["name"].strip().lower() == wanted]
        if len(matches) == 1:
            return matches[0]
        names = ", ".join(sorted(f"{v['name']} ({v['id']})" for v in items))
        raise ToolError(f"Unknown voice {voice!r}. Available voices: {names}")

    async def wait_for(self, generation_id: str, timeout_s: float) -> dict[str, Any]:
        """Follow SSE until the generation reaches a terminal status; poll if the stream is unavailable."""
        deadline = time.monotonic() + timeout_s
        with contextlib.suppress(TimeoutError, httpx.HTTPError, ValueError):
            await asyncio.wait_for(
                self._follow_sse(generation_id), timeout=max(0.1, deadline - time.monotonic())
            )
        while True:
            gen = await self.request("GET", f"/api/generations/{generation_id}")
            if gen["status"] in TERMINAL or time.monotonic() >= deadline:
                return gen
            await asyncio.sleep(min(POLL_S, max(0.0, deadline - time.monotonic())))

    async def _follow_sse(self, generation_id: str) -> None:
        async with (
            self.client(timeout=None) as c,
            c.stream(
                "GET", f"/api/generations/{generation_id}/events", headers={"Accept": "text/event-stream"}
            ) as r,
        ):
            if r.status_code != 200:
                raise ValueError(f"SSE HTTP {r.status_code}")
            event, data = "message", []
            async for line in r.aiter_lines():
                if line.startswith(":"):
                    continue
                if not line:
                    if (
                        event == "generation"
                        and data
                        and json.loads("\n".join(data)).get("status") in TERMINAL
                    ):
                        return
                    event, data = "message", []
                    continue
                field, _, value = line.partition(":")
                value = value[1:] if value.startswith(" ") else value
                if field == "event":
                    event = value
                elif field == "data":
                    data.append(value)

    async def export_path(self, generation_id: str, fmt: str) -> str:
        """Build the export through the API, then return its absolute path on this machine."""
        generation_id = check_id(generation_id, "generation id")
        if fmt not in EXPORT_FORMATS:
            raise ToolError(f"format must be one of {', '.join(EXPORT_FORMATS)}.")
        data = self.settings.data.expanduser()
        try:
            async with self.client(timeout=600) as c:
                resp = await c.get(f"/api/generations/{generation_id}/export/{fmt}")
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise VoiceloomDown(not_running_message(self.url)) from exc
        if resp.status_code >= 400:
            raise ToolError(self._error_text(resp))
        local = (data / "blobs" / _export_key(generation_id, fmt)).resolve()
        if not _inside(local, data / "blobs"):
            raise ToolError("Refusing an export path outside VOICELOOM_DATA/blobs.")
        if local.is_file():
            return str(local)
        # The API keeps its data elsewhere (another machine or VOICELOOM_DATA): save our own copy.
        copy = (data / "mcp-exports" / generation_id / f"narration.{fmt}").resolve()
        if not _inside(copy, data / "mcp-exports"):
            raise ToolError("Refusing an export path outside VOICELOOM_DATA/mcp-exports.")
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(resp.content)
        return str(copy)


def _summary(gen: dict[str, Any]) -> dict[str, Any]:
    segments = gen.get("segments") or []
    return {
        "id": gen["id"],
        "title": gen.get("title") or "",
        "status": gen["status"],
        "voice_id": gen.get("voice_id"),
        "created_at": gen.get("created_at"),
        "segments": [
            {
                "index": i,
                "segment_id": s["id"],
                "text": s["text"],
                "status": s["status"],
                "duration_s": s.get("duration_s"),
                "error": s.get("error"),
            }
            for i, s in enumerate(sorted(segments, key=lambda s: s["idx"]), start=1)
        ],
    }


def build_server(
    settings: Settings | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> MCPServer:
    settings = settings or Settings()
    api = VoiceloomAPI(settings, transport=transport)
    server = MCPServer(
        "voiceloom",
        instructions=(
            "Voiceloom turns text into speech on this Mac with stock or cloned voices. "
            "Use list_voices to pick a voice, then generate_speech. "
            "Audio files are returned as absolute paths."
        ),
    )

    @server.tool()
    async def list_voices() -> dict[str, Any]:
        """List the stock and cloned voices (id, name, kind, engine, language, status)."""
        voices = await api.request("GET", "/api/voices")
        items = voices["items"] if isinstance(voices, dict) else voices
        keys = ("id", "name", "kind", "engine", "language", "status")
        return {"voices": [{k: v.get(k) for k in keys} for v in items]}

    @server.tool()
    async def generate_speech(
        text: str, voice: str, title: str | None = None, wait: bool = True, timeout_s: float = 600
    ) -> dict[str, Any]:
        """Generate speech for `text` with a voice (id or name). With wait=true, waits up to timeout_s and
        returns the absolute paths of the WAV, MP3 and timings JSON files."""
        v = await api.resolve_voice(voice)
        body: dict[str, Any] = {"text": text, "voice_id": v["id"]}
        if title:
            body["title"] = title
        gen = await api.request("POST", "/api/generations", json=body)
        check_id(gen.get("id"), "generation id")
        result: dict[str, Any] = {"generation_id": gen["id"], "status": gen["status"], "voice": v["name"]}
        if not wait:
            return result
        gen = await api.wait_for(gen["id"], max(1.0, float(timeout_s)))
        result["status"] = gen["status"]
        if gen["status"] == "done":
            result["files"] = {
                "wav": await api.export_path(gen["id"], "wav"),
                "mp3": await api.export_path(gen["id"], "mp3"),
                "timings": await api.export_path(gen["id"], "json"),
            }
        elif gen["status"] in TERMINAL:
            failed = [s for s in _summary(gen)["segments"] if s["status"] != "done"]
            result["failed_segments"] = failed
            result["hint"] = "Fix or regenerate the failed segments with regenerate_segment, then export."
        else:
            result["hint"] = (
                f"Still {gen['status']} after {timeout_s:g} s; check it later with get_generation."
            )
        return result

    @server.tool()
    async def get_generation(id: str) -> dict[str, Any]:
        """A generation's status and its segments (1-based index, text, status, duration, error)."""
        return _summary(await api.request("GET", f"/api/generations/{check_id(id)}"))

    @server.tool()
    async def regenerate_segment(generation_id: str, index: int, text: str | None = None) -> dict[str, Any]:
        """Regenerate one segment (1-based index). With text, the segment's text is replaced first."""
        generation_id = check_id(generation_id, "generation_id")
        gen = _summary(await api.request("GET", f"/api/generations/{generation_id}"))
        if not 1 <= index <= len(gen["segments"]):
            raise ToolError(f"index must be between 1 and {len(gen['segments'])}.")
        seg_id = check_id(gen["segments"][index - 1]["segment_id"], "segment id")
        base = f"/api/generations/{generation_id}/segments/{seg_id}"
        if text is not None:
            seg = await api.request("PATCH", base, json={"text": text})
        else:
            seg = await api.request("POST", f"{base}/regenerate")
        seg = seg or {}
        return {
            "generation_id": generation_id,
            "index": index,
            "segment_id": seg_id,
            "status": seg.get("status"),
        }

    @server.tool()
    async def export_generation(id: str, format: str = "wav") -> dict[str, Any]:
        """Export a finished generation as wav, mp3, json (timings) or srt; returns the absolute file path."""
        id = check_id(id)
        fmt = format.lower().lstrip(".")
        if fmt not in EXPORT_FORMATS:
            raise ToolError(f"format must be one of {', '.join(EXPORT_FORMATS)}.")
        return {"generation_id": id, "format": fmt, "path": await api.export_path(id, fmt)}

    @server.tool()
    async def list_history(limit: int = 20, query: str | None = None) -> dict[str, Any]:
        """Recent generations, newest first, optionally filtered by title or text."""
        limit = max(1, min(50, int(limit)))
        params: dict[str, Any] = {"page": 1}
        if query:
            params["q"] = query
        page = await api.request("GET", "/api/generations", params=params)
        keys = ("id", "title", "status", "voice_id", "created_at", "segment_count", "total_duration_s")
        return {
            "total": page.get("total"),
            "items": [{k: g.get(k) for k in keys} for g in page["items"][:limit]],
        }

    return server


def main() -> None:
    build_server().run("stdio")


__all__ = ["VoiceloomAPI", "build_server", "check_id", "main", "not_running_message"]
