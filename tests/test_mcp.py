"""MCP server (FR-18, AC-10): six tools over a mocked REST API, through a real in-memory MCP session."""

from __future__ import annotations

import json
import re
from pathlib import Path

import anyio
import httpx
import pytest
from mcp import Client

from voiceloom.config import Settings
from voiceloom.mcp.server import build_server

VOICES = [
    {
        "id": "af_heart",
        "name": "Heart",
        "kind": "stock",
        "engine": "kokoro",
        "language": "en-us",
        "status": "ready",
    },
    {
        "id": "01JCLONEDVOICE0000000000AA",
        "name": "My Voice",
        "kind": "cloned",
        "engine": "qwen3tts",
        "language": "en",
        "status": "ready",
    },
]


class FakeAPI:
    """Just enough of the Voiceloom REST API, served through httpx.MockTransport."""

    def __init__(self, data_dir: Path, *, final_status="done", sse=True, write_local=True) -> None:
        self.data_dir = data_dir
        self.final_status = final_status
        self.sse = sse
        self.write_local = write_local
        self.generations: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict | None]] = []
        self.polls = 0

    def _gen(self, gid, status):
        g = self.generations[gid]
        g["status"] = status
        for i, s in enumerate(g["segments"]):
            s["status"] = (
                "failed" if status == "partial" and i == 1 else ("done" if status != "queued" else "queued")
            )
        return g

    def handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        body = json.loads(request.content) if request.content else None
        self.calls.append((method, path, body))
        assert "origin" not in request.headers  # MCP is a non-browser client
        if path == "/api/voices" and method == "GET":
            return httpx.Response(200, json=VOICES)
        if path == "/api/generations" and method == "POST":
            gid = f"01JGEN{len(self.generations):020d}"
            parts = [p for p in re.split(r"(?<=[.!?])\s+", body["text"]) if p]
            self.generations[gid] = {
                "id": gid,
                "title": body.get("title", ""),
                "voice_id": body["voice_id"],
                "status": "queued",
                "created_at": "2026-12-10T00:00:00Z",
                "segments": [
                    {
                        "id": f"01JSEG{gid[-6:]}{i:014d}",
                        "idx": float(i + 1),
                        "text": t,
                        "status": "queued",
                        "duration_s": None,
                        "error": None,
                    }
                    for i, t in enumerate(parts)
                ],
            }
            return httpx.Response(201, json=self.generations[gid])
        if path == "/api/generations" and method == "GET":
            items = list(self.generations.values())[::-1]
            if q := request.url.params.get("q"):
                items = [g for g in items if q.lower() in g["title"].lower()]
            return httpx.Response(200, json={"items": items, "page": 1, "page_size": 50, "total": len(items)})
        m = re.fullmatch(r"/api/generations/(\w+)(/.*)?", path)
        if not m or m.group(1) not in self.generations:
            return httpx.Response(
                404, json={"error": {"code": "not_found", "message": "Generation not found."}}
            )
        gid, rest = m.group(1), m.group(2) or ""
        if rest == "/events":
            if not self.sse:
                return httpx.Response(404, json={"error": {"code": "not_found", "message": "no sse"}})
            g = self._gen(gid, self.final_status)
            first = g["segments"][0]["id"]
            stream = (
                ": keep-alive\n\n"
                f"id: 1\nevent: segment\ndata: {json.dumps({'segment_id': first, 'status': 'done'})}\n\n"
                f"id: 2\nevent: generation\ndata: {json.dumps({'status': self.final_status, 'total': 2})}\n\n"
            )
            return httpx.Response(200, text=stream, headers={"content-type": "text/event-stream"})
        if rest == "" and method == "GET":
            self.polls += 1
            status = self.generations[gid]["status"]
            if not self.sse:  # polling fallback: finished after the second poll
                status = self.final_status if self.polls >= 2 else "generating"
            return httpx.Response(200, json=self._gen(gid, status))
        if m2 := re.fullmatch(r"/export/(\w+)", rest):
            fmt = m2.group(1)
            g = self.generations[gid]
            if g["status"] != "done":
                return httpx.Response(
                    409,
                    json={
                        "error": {
                            "code": "export_not_ready",
                            "message": "Not ready.",
                            "details": {"not_ready": [2]},
                        }
                    },
                )
            content = f"{fmt}-bytes".encode()
            if self.write_local:  # the API writes into the shared data folder
                local = self.data_dir / "blobs" / "exports" / gid / f"narration.{fmt}"
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(content)
            return httpx.Response(200, content=content)
        if m3 := re.fullmatch(r"/segments/(\w+)(/regenerate)?", rest):
            seg = next(s for s in self.generations[gid]["segments"] if s["id"] == m3.group(1))
            if method == "PATCH":
                seg["text"] = body["text"]
            seg["status"] = "queued"
            return httpx.Response(200, json=seg)
        return httpx.Response(405)


@pytest.fixture
def mcp_settings(tmp_path):
    return Settings(data=tmp_path / "data", url="http://127.0.0.1:7860")


def call(server, tool, args=None):
    async def go():
        async with Client(server) as client:
            return await client.call_tool(tool, args or {})

    return anyio.run(go)


def payload(result):
    assert not result.is_error, result.content
    if result.structured_content is not None:
        return result.structured_content
    return json.loads(result.content[0].text)


def server_for(api: FakeAPI, settings: Settings):
    return build_server(settings, transport=httpx.MockTransport(api.handler))


def test_six_tools_listed_with_schemas(mcp_settings, tmp_path):
    server = server_for(FakeAPI(tmp_path), mcp_settings)

    async def go():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    tools = {t.name: t for t in anyio.run(go)}
    assert set(tools) == {
        "list_voices",
        "generate_speech",
        "get_generation",
        "regenerate_segment",
        "export_generation",
        "list_history",
    }
    gs = tools["generate_speech"].input_schema
    assert set(gs["required"]) == {"text", "voice"}
    assert {"title", "wait", "timeout_s"} <= set(gs["properties"])
    assert gs["properties"]["wait"]["default"] is True and gs["properties"]["timeout_s"]["default"] == 600
    assert set(tools["regenerate_segment"].input_schema["required"]) == {"generation_id", "index"}
    assert all(t.description for t in tools.values())


def test_list_voices_matches_rest(mcp_settings, tmp_path):
    api = FakeAPI(tmp_path)
    out = payload(call(server_for(api, mcp_settings), "list_voices"))
    assert [v["id"] for v in out["voices"]] == [v["id"] for v in VOICES]
    assert out["voices"][0] == {
        k: VOICES[0][k] for k in ("id", "name", "kind", "engine", "language", "status")
    }
    assert api.calls == [("GET", "/api/voices", None)]


def test_generate_speech_wait_returns_paths(mcp_settings):
    api = FakeAPI(mcp_settings.data)
    out = payload(
        call(
            server_for(api, mcp_settings),
            "generate_speech",
            {"text": "Hello there. Second line.", "voice": "Heart", "title": "Demo"},
        )
    )
    assert out["status"] == "done" and out["voice"] == "Heart"
    files = out["files"]
    assert set(files) == {"wav", "mp3", "timings"}
    for fmt, key in (("wav", "wav"), ("mp3", "mp3"), ("json", "timings")):
        p = Path(files[key])
        assert p.is_absolute() and p.is_file() and p.name == f"narration.{fmt}"
        assert p.read_bytes() == f"{fmt}-bytes".encode()
    post = next(c for c in api.calls if c[0] == "POST")
    assert post[2] == {"text": "Hello there. Second line.", "voice_id": "af_heart", "title": "Demo"}
    assert ("GET", f"/api/generations/{out['generation_id']}/events", None) in api.calls


def test_generate_speech_polls_when_sse_unavailable(mcp_settings, monkeypatch):
    monkeypatch.setattr("voiceloom.mcp.server.POLL_S", 0.01)
    api = FakeAPI(mcp_settings.data, sse=False)
    out = payload(
        call(server_for(api, mcp_settings), "generate_speech", {"text": "Hi.", "voice": "af_heart"})
    )
    assert out["status"] == "done" and Path(out["files"]["wav"]).is_file()
    assert api.polls >= 2


def test_generate_speech_without_wait_and_partial(mcp_settings):
    out = payload(
        call(
            server_for(FakeAPI(mcp_settings.data), mcp_settings),
            "generate_speech",
            {"text": "Hi.", "voice": "my voice", "wait": False},
        )
    )
    assert out["status"] == "queued" and "files" not in out
    partial = payload(
        call(
            server_for(FakeAPI(mcp_settings.data, final_status="partial"), mcp_settings),
            "generate_speech",
            {"text": "A. B. C.", "voice": "Heart"},
        )
    )
    assert partial["status"] == "partial" and "files" not in partial
    assert [s["index"] for s in partial["failed_segments"]] == [2]


def test_export_copies_file_when_api_data_is_elsewhere(mcp_settings, tmp_path):
    api = FakeAPI(tmp_path, write_local=False)
    server = server_for(api, mcp_settings)
    gen = payload(call(server, "generate_speech", {"text": "Hi.", "voice": "Heart", "wait": False}))
    api._gen(gen["generation_id"], "done")
    out = payload(call(server, "export_generation", {"id": gen["generation_id"], "format": "srt"}))
    p = Path(out["path"])
    assert p.is_absolute() and p.read_bytes() == b"srt-bytes" and "mcp-exports" in p.parts


def test_get_generation_regenerate_and_history(mcp_settings):
    api = FakeAPI(mcp_settings.data)
    server = server_for(api, mcp_settings)
    gid = payload(call(server, "generate_speech", {"text": "One. Two.", "voice": "Heart", "title": "Story"}))[
        "generation_id"
    ]
    got = payload(call(server, "get_generation", {"id": gid}))
    assert [s["index"] for s in got["segments"]] == [1, 2] and got["status"] == "done"
    seg2 = got["segments"][1]["segment_id"]
    edited = payload(call(server, "regenerate_segment", {"generation_id": gid, "index": 2, "text": "Deux."}))
    assert edited["segment_id"] == seg2 and edited["status"] == "queued"
    assert ("PATCH", f"/api/generations/{gid}/segments/{seg2}", {"text": "Deux."}) in api.calls
    payload(call(server, "regenerate_segment", {"generation_id": gid, "index": 1}))
    assert api.calls[-1][1].endswith("/regenerate") and api.calls[-1][0] == "POST"
    bad = call(server, "regenerate_segment", {"generation_id": gid, "index": 5})
    assert bad.is_error and "between 1 and 2" in bad.content[0].text
    hist = payload(call(server, "list_history", {"limit": 5, "query": "sto"}))
    assert hist["total"] == 1 and hist["items"][0]["id"] == gid


def test_api_errors_are_mapped(mcp_settings, tmp_path):
    api = FakeAPI(tmp_path, final_status="partial")
    server = server_for(api, mcp_settings)
    # a well-formed ULID the API does not know ("01JNOPE…" was not a ULID: O is outside Crockford base32)
    missing = call(server, "get_generation", {"id": "01JNXPE0000000000000000000"})
    assert missing.is_error and "Generation not found. (not_found)" in missing.content[0].text
    gid = payload(call(server, "generate_speech", {"text": "A. B.", "voice": "Heart"}))["generation_id"]
    not_ready = call(server, "export_generation", {"id": gid, "format": "mp3"})
    assert not_ready.is_error and "export_not_ready" in not_ready.content[0].text
    unknown = call(server, "generate_speech", {"text": "x", "voice": "Nobody"})
    assert (
        unknown.is_error
        and "Unknown voice" in unknown.content[0].text
        and "Heart (af_heart)" in unknown.content[0].text
    )
    badfmt = call(server, "export_generation", {"id": gid, "format": "flac"})
    assert badfmt.is_error


BAD_IDS = [
    "../../../../tmp/pwned",
    "01JGEN00000000000000000000/../../x",
    "01JGEN0000000000000000000?",
    "01JGEN00000000000000000000?format=x",
    "a/b",
    "..",
]


@pytest.mark.parametrize("bad", BAD_IDS)
def test_tools_reject_ids_that_are_not_ulids(mcp_settings, tmp_path, bad):
    api = FakeAPI(tmp_path, write_local=False)
    server = server_for(api, mcp_settings)
    for tool, args in (
        ("get_generation", {"id": bad}),
        ("export_generation", {"id": bad, "format": "wav"}),
        ("regenerate_segment", {"generation_id": bad, "index": 1}),
    ):
        result = call(server, tool, args)
        assert result.is_error and "must be a Voiceloom id" in result.content[0].text, (tool, bad)
    assert api.calls == []  # nothing reached the API
    assert not (mcp_settings.data / "mcp-exports").exists()
    assert not list(tmp_path.parent.glob("**/pwned"))


def test_export_path_refuses_a_crafted_generation_id_from_the_api(mcp_settings, tmp_path):
    """Even if a (compromised) API hands back a path-like generation id, nothing is written."""

    def evil(request):
        if request.url.path == "/api/voices":
            return httpx.Response(200, json=VOICES)
        return httpx.Response(201, json={"id": "../../evil", "status": "queued"})

    server = build_server(mcp_settings, transport=httpx.MockTransport(evil))
    result = call(server, "generate_speech", {"text": "Hi.", "voice": "Heart", "wait": False})
    assert result.is_error and "must be a Voiceloom id" in result.content[0].text
    assert not (tmp_path / "evil").exists()


def test_export_path_stays_inside_the_data_folder(mcp_settings, tmp_path):
    import anyio as _anyio

    from voiceloom.mcp.server import VoiceloomAPI

    api = VoiceloomAPI(mcp_settings, transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"x")))
    for bad in ("../../escape", "01JGEN00000000000000000000/../.."):
        with pytest.raises(Exception, match="must be a Voiceloom id"):
            _anyio.run(api.export_path, bad, "wav")
    with pytest.raises(Exception, match="format must be one of"):
        _anyio.run(api.export_path, "01JGEN00000000000000000000", "../../x")
    good = _anyio.run(api.export_path, "01JGEN00000000000000000000", "wav")
    assert Path(good).is_relative_to((mcp_settings.data / "mcp-exports").resolve())


def test_api_down_message(mcp_settings):
    def refuse(request):
        raise httpx.ConnectError("Connection refused", request=request)

    server = build_server(mcp_settings, transport=httpx.MockTransport(refuse))
    for tool, args in (("list_voices", {}), ("list_history", {})):
        result = call(server, tool, args)
        assert result.is_error
        text = result.content[0].text
        assert "Voiceloom is not running" in text and "./start.sh" in text and "127.0.0.1:7860" in text


def test_api_down_real_socket(tmp_path):
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # nothing listens here once closed
    server = build_server(Settings(data=tmp_path, url=f"http://127.0.0.1:{port}"))
    result = call(server, "list_voices")
    assert result.is_error and "Voiceloom is not running" in result.content[0].text


def test_mcp_import_stays_light():
    import subprocess
    import sys

    code = (
        "import sys, voiceloom.mcp.server\n"
        "bad = [m for m in ('mlx', 'mlx_audio', 'torch', 'misaki', 'numpy') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    subprocess.run([sys.executable, "-c", code], check=True)
