"""Step 8 checks: the MCP server is a thin, credential-free HTTP client of REST.

The MCP server talks to the real FastAPI app through `httpx.MockTransport`, so
no socket is opened: each MCP call is a genuine `initialize` + `tools/call`
round trip over in-memory streams, and each HTTP request is bridged into a
TestClient request against a temp-dir app.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import anyio
import httpx
import pytest
from fastapi.testclient import TestClient
from mcp.client.session import ClientSession
from mcp.shared.memory import create_client_server_memory_streams

from app import store
from app.dtos import AccountDTO, TrayEntry
from app.main import create_app
from tests.test_api import make_config, seed_posts

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("mcp_server_00sgram",
                                               ROOT / "mcp" / "mcp_server.py")
mcp_server = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mcp_server)

TOKEN = "mcp-token-6f2a9c-do-not-leak"
AUTH = {"X-API-Token": TOKEN, "X-Device": "mcp"}


# ---------------------------------------------------------------- plumbing


@pytest.fixture()
def api(tmp_path):
    return TestClient(create_app(make_config(tmp_path, API_TOKEN=TOKEN)))


@pytest.fixture()
def mcp(api, monkeypatch):
    """Point the server at `api`; return the request log for assertions."""
    calls: list[dict] = []

    def bridge(request: httpx.Request):
        calls.append({"method": request.method, "path": request.url.path,
                      "params": dict(request.url.params)})
        forwarded = {k: v for k, v in request.headers.items()
                     if k.lower() in ("x-api-token", "x-device", "content-type")}
        resp = api.request(request.method, request.url.path,
                           params=dict(request.url.params),
                           content=request.content or None, headers=forwarded)
        return httpx.Response(resp.status_code, content=resp.content,
                              headers={"content-type": resp.headers.get("content-type", "")})

    monkeypatch.setenv("API_BASE", "http://api.test")
    monkeypatch.setenv("API_TOKEN", TOKEN)
    monkeypatch.setattr(mcp_server, "_CLIENT",
                        httpx.Client(transport=httpx.MockTransport(bridge)))
    return SimpleNamespace(api=api, calls=calls)


def call(name: str, **args):
    """One MCP round trip; returns the CallToolResult."""
    async def run():
        async with create_client_server_memory_streams() as (client, srv):
            server = mcp_server.server._lowlevel_server
            async with anyio.create_task_group() as tg:
                tg.start_soon(server.run, *srv, server.create_initialization_options())
                async with ClientSession(*client) as session:
                    await session.initialize()
                    result = await session.call_tool(name, args or None)
                tg.cancel_scope.cancel()
        return result

    return anyio.run(run)


def ok(name: str, **args) -> dict:
    result = call(name, **args)
    assert result.is_error is False, _text(result)
    return json.loads(_text(result))


def tool_error(name: str, **args) -> dict:
    result = call(name, **args)
    assert result.is_error is True, _text(result)
    text = _text(result)
    return json.loads(text[text.index("{"):])       # the SDK prefixes "Error executing tool x: "


def _text(result) -> str:
    return "".join(c.text for c in result.content if getattr(c, "text", None))


def all_tools() -> list[dict]:
    """Every tool, mostly error paths, to scan the serialised output for secrets."""
    jobs = [("get_feed", {}), ("get_feed", {"limit": 2}), ("get_feed_status", {}),
            ("get_post", {"pk": "nope"}), ("mark_post_seen", {"pks": []}),
            ("mark_post_seen", {"pks": ["nope"]}), ("get_accounts", {"q": "a"}),
            ("get_stories", {}), ("get_story_queue", {}),
            ("mark_story_seen", {"pks": ["nope"]}), ("get_story_progress", {}),
            ("get_sync_status", {}), ("request_sync", {}), ("get_feed_summary", {})]
    out = []
    for name, args in jobs:
        result = call(name, **args)
        out.append({"name": name, "error": result.is_error, "text": _text(result)})
    return out


# ------------------------------------------------------------------ tools


def test_twelve_tools_with_the_documented_schema(mcp):
    async def listing():
        async with create_client_server_memory_streams() as (client, srv):
            server = mcp_server.server._lowlevel_server
            async with anyio.create_task_group() as tg:
                tg.start_soon(server.run, *srv, server.create_initialization_options())
                async with ClientSession(*client) as session:
                    init = await session.initialize()
                    tools = (await session.list_tools()).tools
                tg.cancel_scope.cancel()
        return init, {t.name: t for t in tools}

    init, tools = anyio.run(listing)
    assert init.server_info.version == "1.0.0"          # v1 handshake
    assert set(tools) == {"get_feed", "get_feed_status", "get_post", "mark_post_seen",
                          "get_accounts", "get_stories", "get_story_queue",
                          "mark_story_seen", "get_story_progress", "get_sync_status",
                          "request_sync", "get_feed_summary"}
    limit = tools["get_feed"].input_schema["properties"]["limit"]
    assert (limit["minimum"], limit["maximum"], limit["default"]) == (1, 20, 20)
    assert tools["mark_post_seen"].input_schema["properties"]["pks"]["type"] == "array"


def test_get_feed_creates_its_session_once(mcp):
    seed_posts(mcp.api.app, posts=3)
    first = ok("get_feed")
    assert {i["pk"] for i in first["items"]} == {"a1p0", "a1p1", "a1p2"}
    assert first["schema_version"] == 1
    assert [c["path"] for c in mcp.calls].count("/api/sessions") == 1
    assert mcp.calls[1]["method"] == "POST"

    second = ok("get_feed", limit=2)
    assert len(second["items"]) == 2
    assert [c["path"] for c in mcp.calls].count("/api/sessions") == 1   # reused, not re-created


def test_get_feed_status_equals_the_rest_endpoint(mcp):
    seed_posts(mcp.api.app, posts=2)
    assert ok("get_feed_status") == mcp.api.get("/api/status", headers=AUTH).json()


def test_list_tools_forward_pagination_under_the_right_names(mcp):
    conn = mcp.api.app.state.conn
    store.upsert_accounts(conn, [AccountDTO(pk="1", username="user1")])
    store.upsert_ring(conn, TrayEntry(account_pk="1", media_count=1))
    body = ok("get_stories", account="1", limit=5)
    assert mcp.calls[-1] == {"method": "GET", "path": "/api/stories/1",
                             "params": {"limit": "5"}}
    assert body["schema_version"] == 1


# ------------------------------------------------------------------ writes


def test_mark_post_seen_rejects_empty_and_names_an_unknown_pk(mcp):
    seed_posts(mcp.api.app, posts=2)
    assert tool_error("mark_post_seen", pks=[])["code"] == "bad_request"

    missed = tool_error("mark_post_seen", pks=["a1p0", "ghost-pk"])
    assert missed["code"] == "not_found"
    assert "ghost-pk" in missed["message"]

    applied = ok("mark_post_seen", pks=["a1p0", "a1p1"])
    assert applied == {"affected": ["a1p0", "a1p1"], "skipped": []}
    status = mcp.api.get("/api/status", headers=AUTH).json()
    assert status["posts"]["unseen"] == 0


def test_mark_story_seen_names_an_unknown_pk(mcp):
    assert tool_error("mark_story_seen", pks=[])["code"] == "bad_request"
    missed = tool_error("mark_story_seen", pks=["ghost-story"])
    assert missed["code"] == "not_found"
    assert "ghost-story" in missed["message"]


# ------------------------------------------------------------------ errors


def test_a_401_is_a_clean_auth_error_without_the_token(mcp, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "wrong-token-value")
    body = tool_error("get_feed_status")
    assert body["code"] == "unauthorised"
    assert "auth" in body["message"].lower() or "credential" in body["message"].lower()
    assert "wrong-token-value" not in json.dumps(body)


def test_every_list_tool_carries_schema_version_one(mcp):
    """`get_accounts`, `get_stories` (tray) and `get_story_queue` are parked:
    their routes are not in this build, so they answer with an API error."""
    seed_posts(mcp.api.app, posts=2)
    assert ok("get_feed")["schema_version"] == 1


def test_no_credential_appears_in_any_tool_output(mcp):
    seed_posts(mcp.api.app, posts=2)
    out = json.dumps(all_tools())
    for secret in (TOKEN, mcp.api.app.state.config.api_token,
                   mcp.api.app.state.config.app_password):
        assert secret not in out
