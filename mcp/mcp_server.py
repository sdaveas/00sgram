"""00sgram MCP server (design §6): a thin HTTP client of the REST API.

Run as a stdio subprocess by the agent. It owns no database and no Instagram
credentials; every call is a REST request with `X-Device: mcp`, so MCP cannot
disagree with REST and gets its own feed session. Configuration is
`API_BASE` + `API_TOKEN` from the environment (see README, "MCP").
"""
from __future__ import annotations

import json
import os
from typing import Annotated, Any
from urllib.parse import quote

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

DEVICE = "mcp"
SCHEMA_VERSION = 1

Limit = Annotated[int, Field(ge=1, le=20, description="Page size, 1..20.")]


class _Fail(ToolError):
    """A failure the model reads as `{code, message}`; never a traceback."""

    def __init__(self, code: str, message: str):
        self.code, self.message = code, _redact(message)
        super().__init__(json.dumps({"code": code, "message": self.message}))


def _redact(text: str) -> str:
    token = os.environ.get("API_TOKEN", "")
    return text.replace(token, "<redacted>") if token else text


def _client() -> httpx.Client:
    # ponytail: one shared client, one timeout, no retries. The API is on the
    # same LAN; a retry loop would just hide a dead API from the agent.
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = httpx.Client(timeout=20.0)
    return _CLIENT


_CLIENT: httpx.Client | None = None


def _request(method: str, path: str, **kw) -> Any:
    base = os.environ.get("API_BASE", "").rstrip("/")
    token = os.environ.get("API_TOKEN", "")
    if not base or not token:
        raise _Fail("not_configured",
                    "API_BASE and API_TOKEN must be set in this MCP server's environment")
    headers = {"X-API-Token": token, "X-Device": DEVICE, "Accept": "application/json"}
    try:
        resp = _client().request(method, base + path, headers=headers, **kw)
    except httpx.HTTPError as exc:
        raise _Fail("unreachable",
                    f"cannot reach the 00sgram API at {base} ({type(exc).__name__})") from None
    if resp.status_code >= 400:
        raise _api_error(resp)
    try:
        return resp.json()
    except ValueError:
        raise _Fail("bad_response", f"the API returned non-JSON ({resp.status_code})") from None


def _api_error(resp: httpx.Response) -> _Fail:
    if resp.status_code in (401, 403):
        # Deliberately not the upstream body: the fix is the token, and the
        # token must never be echoed back into a transcript.
        return _Fail("unauthorised",
                     "the API rejected the MCP credentials (check API_TOKEN and the X-Device header)")
    try:
        err = resp.json().get("error") or {}
    except (ValueError, AttributeError):
        err = {}
    return _Fail(str(err.get("code") or f"http_{resp.status_code}"),
                 str(err.get("message") or resp.reason_phrase))


def _get(path: str, **params) -> Any:
    return _request("GET", path, params={k: v for k, v in params.items() if v is not None})


def _post(path: str, **body) -> Any:
    return _request("POST", path, json=body or None)


def _session() -> int:
    """The MCP device's open session, creating it when there is none (§6).

    The API answers `null` for "no deck open" rather than a 404 — no deck is a
    normal state. Reading `["id"]` off that null is what broke every first call.
    """
    try:
        current = _get("/api/sessions/current")
    except _Fail as exc:
        if exc.code != "not_found":
            raise
        current = None
    if current:
        return int(current["id"])
    return int(_post("/api/sessions", mode="unseen", filters={})["session"])


def _pks(pks: list[str]) -> list[str]:
    keys = list(dict.fromkeys(p.strip() for p in pks if p and p.strip()))
    if not keys:
        raise _Fail("bad_request", "pks must contain at least one pk")
    return keys


def _pk(pk: str) -> str:
    if not pk or not pk.strip() or "/" in pk:
        raise _Fail("bad_request", "invalid pk")
    return quote(pk.strip(), safe="")


server = MCPServer(
    name="00sgram",
    version="1.0.0",                     # v1 handshake; add schema_version to lists
    instructions=(
        "Read-only Instagram client for one account. Data comes from the local database, "
        "never from Instagram; writes only change seen state. List responses carry "
        "schema_version=1 and a next_cursor (null at the end)."
    ),
)


# ------------------------------------------------------------------- feed


@server.tool()
def get_feed(cursor: str | None = None, limit: Limit = 20) -> dict:
    """One page of the MCP device's current feed session, chronological, cached-only.

    Opens a session with default filters (mode "unseen") when none is open.
    """
    body = _get("/api/feed", session=_session(), cursor=cursor, limit=limit)
    return {**body, "schema_version": SCHEMA_VERSION}


@server.tool()
def get_feed_status() -> dict:
    """Progress through the current feed session plus sync, storage and session health."""
    return _get("/api/status")


@server.tool()
def get_post(pk: str) -> dict:
    """One post with its media resources and seen state."""
    try:
        return _get(f"/api/posts/{_pk(pk)}")
    except _Fail as exc:
        if exc.code == "not_found":
            raise _Fail("not_found", f"unknown post pk: {pk}") from None
        raise


@server.tool()
def mark_post_seen(pks: list[str]) -> dict:
    """Mark posts seen. Returns the pks that were applied and any that were skipped."""
    keys = _pks(pks)
    updated = _post("/api/posts/seen", pks=keys)["updated"]
    if updated < len(keys):
        # ponytail: write then verify. The extra read only happens on a
        # mismatch, and a batch containing a bad pk does not roll back the good
        # ones; re-marking is a no-op.
        for key in keys:
            try:
                _get(f"/api/posts/{_pk(key)}")
            except _Fail as exc:
                if exc.code == "not_found":
                    raise _Fail("not_found", f"unknown post pk: {key}") from None
                raise
    return {"affected": keys, "skipped": []}


@server.tool()
def get_feed_summary() -> dict:
    """Compact state: feed/session counts, sync health, last 5 sync runs."""
    return {"status": _get("/api/status"),
            "sync_runs": _get("/api/sync/runs", limit=5)["items"],
            "schema_version": SCHEMA_VERSION}


# --------------------------------------------------------------- accounts


@server.tool()
def get_accounts(q: str | None = None, cursor: str | None = None, limit: Limit = 20) -> dict:
    """Followed accounts, alphabetical, with unseen counts. `q` filters by username."""
    return {**_get("/api/accounts", q=q, cursor=cursor, limit=limit),
            "schema_version": SCHEMA_VERSION}


# ---------------------------------------------------------------- stories


@server.tool()
def get_stories(account: str | None = None, cursor: str | None = None,
                limit: Limit = 20) -> dict:
    """Story rings, or one account's segments when `account` (an account pk) is given."""
    path = f"/api/stories/{_pk(account)}" if account else "/api/stories"
    return {**_get(path, cursor=cursor, limit=limit), "schema_version": SCHEMA_VERSION}


@server.tool()
def get_story_queue(limit: Limit = 20, cursor: str | None = None) -> dict:
    """Unseen story segments, newest ring first, with accounts whose segments are unfetched."""
    return {**_get("/api/story-queue", limit=limit, cursor=cursor),
            "schema_version": SCHEMA_VERSION}


@server.tool()
def mark_story_seen(pks: list[str]) -> dict:
    """Mark story segments seen. Returns the pks that were applied and any that were skipped."""
    keys = _pks(pks)
    updated = _post("/api/stories/seen", pks=keys)["updated"]
    if updated < len(keys):
        # ponytail: stories have no per-pk GET, so the mismatch path re-posts one
        # pk at a time. A zero rowcount means the pk does not exist (seen state
        # already present still counts as updated).
        for key in keys:
            if _post("/api/stories/seen", pks=[key])["updated"] == 0:
                raise _Fail("not_found", f"unknown story pk: {key}")
    return {"affected": keys, "skipped": []}


@server.tool()
def get_story_progress() -> dict:
    """Story segment totals by state, overall and per freshness tier."""
    return _get("/api/stories/progress")


# ------------------------------------------------------------------- sync


@server.tool()
def get_sync_status(cursor: str | None = None, limit: Limit = 20) -> dict:
    """Sync run history, newest first, plus the current sync state."""
    return {**_get("/api/sync/runs", cursor=cursor, limit=limit),
            "schema_version": SCHEMA_VERSION}


@server.tool()
def request_sync() -> dict:
    """Queue a sync cycle. Never blocks: returns the run id, or coalesced=true."""
    return _post("/api/sync")


if __name__ == "__main__":
    server.run()
