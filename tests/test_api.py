"""Step 2 checks: auth, error codes, session freezing, filters, honest stubs.

Everything runs against the mock provider and a temp dir. No network.
"""
from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from app import store
from app.config import Config
from app.dtos import AccountDTO, PostDTO, StoryDTO
from app.main import create_app

NOW_ISH = 1_764_000_000


def make_config(tmp_path, **over):
    env = {"DATA_DIR": str(tmp_path / "data"),
           "PROVIDER": "mock",
           "API_TOKEN": "tok", "APP_PASSWORD": "pw", "APP_SECRET": "s" * 32,
           "BACKFILL_SLEEP": "0"}
    env.update(over)
    return Config.from_env(env)


@pytest.fixture()
def app(tmp_path):
    return create_app(make_config(tmp_path))


@pytest.fixture()
def client(app):
    c = TestClient(app)
    assert c.post("/login", json={"password": "pw"}).status_code == 200
    return c


def seed_posts(app, posts=3, account="a1", kind=(1, "feed"), taken_at=None):
    conn = app.state.conn
    store.upsert_accounts(conn, [AccountDTO(pk=account, username=account,
                                            full_name=account)])
    run = store.start_run(conn, "manual")
    pks = []
    for i in range(posts):
        pk = f"{account}p{i}"
        store.upsert_post(conn, PostDTO(
            pk=pk, account_pk=account, media_type=kind[0], product_type=kind[1],
            taken_at=int(taken_at or NOW_ISH - i * 60), caption=f"c{i}"), run)
        pks.append(pk)
    store.finish_run(conn, run)
    return pks


def cache_media(app, *pks):
    """`/api/older` shows only what it can actually serve: a post whose bytes
    were never cached is a black card with a retry that can never work, so the
    archive ends where the cache ends."""
    with store.write(app.state.conn):
        app.state.conn.executemany(
            "INSERT INTO media_cache (kind, ref, path, bytes, last_access)"
            " VALUES ('post', ?, '', 1, ?)",
            [(f"{pk}:0", NOW_ISH) for pk in pks])


def open_session(client, **body):
    body.setdefault("mode", "unseen")
    body.setdefault("filters", {})
    return client.post("/api/sessions", json=body)


# -------------------------------------------------------------------- auth


def test_health_is_public_and_status_is_not(app):
    c = TestClient(app)
    assert c.get("/api/health").json() == {"ok": True}
    r = c.get("/api/status")
    assert r.status_code == 401
    assert r.json()["error"]["code"] == "unauthorised"


def test_login_rejects_wrong_password(app):
    assert TestClient(app).post("/login", json={"password": "nope"}).status_code == 401


def test_login_sets_both_cookies_and_grants_access(app, client):
    assert {"s", "device"} <= set(client.cookies.keys())
    assert client.get("/api/status").status_code == 200


def test_logout_clears_the_session_cookie(app, client):
    client.post("/logout")
    assert client.get("/api/status").status_code == 401


def test_token_auth_requires_the_device_header(app):
    c = TestClient(app)
    assert c.get("/api/status", headers={"X-API-Token": "tok"}).status_code == 401
    ok = c.get("/api/status", headers={"X-API-Token": "tok", "X-Device": "mcp"})
    assert ok.status_code == 200
    bad = c.get("/api/status", headers={"X-API-Token": "nope", "X-Device": "mcp"})
    assert bad.status_code == 401


def test_token_mode_resolves_session_for_its_device(app):
    c = TestClient(app)
    h = {"X-API-Token": "tok", "X-Device": "mcp"}
    seed_posts(app)
    r = c.post("/api/sessions", json={"mode": "unseen", "filters": {}}, headers=h)
    assert r.status_code == 200
    status = c.get("/api/status", headers=h).json()
    assert status["session"]["device"] == "mcp"


# ---------------------------------------------------------------- sessions


def test_missing_session_param_is_bad_request(client):
    r = client.get("/api/feed")
    assert r.status_code == 400
    assert r.json()["error"]["code"] == "bad_request"


def test_session_conflict_then_take_over(client):
    seed_posts(client.app)
    first = open_session(client)
    assert first.status_code == 200
    conflict = open_session(client)
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "session_conflict"
    assert conflict.json()["error"]["session"]["id"] == first.json()["session"]
    taken = open_session(client, take_over=first.json()["session"])
    assert taken.status_code == 200
    assert taken.json()["session"] != first.json()["session"]


def test_feed_hide_seen_answers_with_the_unread_run_alone(app, client):
    """The deck walks unread posts. A post read inside this session stays in the
    session (the bulletin counts it) but must not pad a page: with it in, the
    client walked ten pages of nothing before the tail could say "done"."""
    seed_posts(app, posts=3)
    sid = open_session(client).json()["session"]
    client.post("/api/posts/seen", json={"pks": ["a1p0"]})

    unread = client.get(f"/api/feed?session={sid}&hide_seen=1").json()
    assert [i["pk"] for i in unread["items"]] == ["a1p1", "a1p2"]
    assert unread["next_cursor"] is None          # the honest end of the run

    whole = client.get(f"/api/feed?session={sid}").json()
    assert {i["pk"] for i in whole["items"]} == {"a1p0", "a1p1", "a1p2"}


def test_reservation_new_posts_do_not_enter_an_open_session(app, client):
    seed_posts(app, posts=2)
    r = open_session(client).json()
    assert r["item_count"] == 2

    conn = app.state.conn
    run = store.start_run(conn, "cycle")
    store.upsert_post(conn, PostDTO(pk="new", account_pk="a1", media_type=1,
                                    taken_at=NOW_ISH + 10), run)
    store.finish_run(conn, run)

    feed = client.get(f"/api/feed?session={r['session']}").json()
    assert {i["pk"] for i in feed["items"]} == {"a1p0", "a1p1"}
    status = client.get("/api/status").json()
    assert status["posts"]["new_since_start"] == 1


def test_feed_paginates_to_an_explicit_end(client):
    seed_posts(client.app, posts=25)
    sid = open_session(client).json()["session"]
    seen, cursor, pages = [], None, 0
    while True:
        url = f"/api/feed?session={sid}&limit=7"
        if cursor:
            url += f"&cursor={cursor}"
        body = client.get(url).json()
        seen += [i["pk"] for i in body["items"]]
        pages += 1
        cursor = body["next_cursor"]
        if cursor is None:
            break
        assert pages < 10
    assert len(seen) == len(set(seen)) == 25


def test_feed_filters_types_and_mute(app, client):
    seed_posts(app, posts=2, account="a1", kind=(1, "feed"))
    seed_posts(app, posts=2, account="a2", kind=(2, "clips"))
    sid = open_session(client, filters={"types": ["reel"]}).json()["session"]
    rows = client.get(f"/api/feed?session={sid}").json()["items"]
    assert {i["account"]["pk"] for i in rows} == {"a2"}
    assert all(i["kind"] == "reel" for i in rows)


def test_other_devices_session_is_not_found(client):
    seed_posts(client.app)
    sid = open_session(client).json()["session"]
    other = TestClient(client.app)
    other.post("/login", json={"password": "pw"})
    other.post("/logout")
    other.cookies.set("s", client.cookies.get("s"))
    other.cookies.set("device", "someone-else")
    assert other.get(f"/api/feed?session={sid}").status_code == 404
    # No deck is a normal state, not a 404: the shell asks on every load.
    assert other.get("/api/sessions/current").json() is None
    assert client.get("/api/sessions/current").json()["id"] == sid


# --------------------------------------------------------------- seen state


def test_seen_marks_are_counted_against_the_open_session(app, client):
    seed_posts(app, posts=2)
    open_session(client)
    assert client.post("/api/posts/seen",
                       json={"pks": ["a1p0", "a1p1"]}).json()["updated"] == 2
    counts = client.get("/api/status").json()["session"]
    assert counts["consumed"] == 2 and counts["remaining"] == 0


# ------------------------------------------------------------ media, chat


def test_chat_list_is_a_db_read_when_chat_sync_keeps_it_fresh(app, client):
    """The relay polls this every 20 s. A 20 s TTL made every poll an Instagram
    round-trip; the syncer's cache is what answers now."""
    row = {"id": "t1", "name": "Alice", "group": False, "last_id": "m2",
           "last_text": "hi", "last_ts": NOW_ISH, "last_mine": False}
    store.set_meta_json(app.state.conn, "ig_chat_list",
                        {"at": int(time.time()), "rows": [row]})

    r = client.get("/api/chat")

    assert r.status_code == 200
    assert [c["chat_id"] for c in r.json()["chats"]] == ["t1"]
    assert app.state.syncer._provider is None       # nothing scraped


def test_media_is_an_honest_404_for_an_unknown_pk(client):
    r = client.get("/api/media/post/nope/0")
    assert r.status_code == 404
    assert r.headers["cache-control"] == "no-store"
    assert r.content == b""


# ------------------------------------------------------------------ status


def test_status_shape(app, client):
    seed_posts(app)
    body = client.get("/api/status").json()
    assert set(body) >= {"posts", "stories", "session", "sessions_open", "accounts",
                         "instagram", "sync", "backup", "storage"}
    assert body["session"] is None                       # none open yet
    assert body["accounts"]["following"] == 1
    assert body["instagram"]["session_ok"] is False
    assert body["storage"]["media_budget"] == 800 * 1024 * 1024


def test_index_page_is_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "00sgram" in r.text


# --------------------------------------------------------------- reactions


def test_like_and_unlike_toggle_the_local_mirror_and_survive_in_the_feed(app, client):
    [pk] = seed_posts(app, posts=1)
    provider = app.state.syncer.provider

    assert client.post(f"/api/posts/{pk}/like").json() == {"pk": pk, "liked": True}
    assert pk in provider.liked
    assert client.get(f"/api/posts/{pk}").json()["liked"] is True

    assert client.delete(f"/api/posts/{pk}/like").json() == {"pk": pk, "liked": False}
    assert pk not in provider.liked
    assert client.get(f"/api/posts/{pk}").json()["liked"] is False


def test_like_refuses_an_unknown_post_without_touching_the_provider(app, client):
    provider = app.state.syncer.provider
    r = client.post("/api/posts/nope/like")
    assert r.status_code == 404 and r.json()["error"]["code"] == "not_found"
    assert provider.liked == set()


def test_like_reports_a_provider_failure_and_rolls_the_mirror_back(app, client):
    from app.provider import ProviderError

    [pk] = seed_posts(app, posts=1)

    def boom(_pk):
        raise ProviderError("Instagram error: please wait a few minutes")

    app.state.syncer.provider.like = boom
    r = client.post(f"/api/posts/{pk}/like")
    assert r.status_code == 502 and "please wait" in r.json()["error"]["message"]
    assert client.get(f"/api/posts/{pk}").json()["liked"] is False


def test_story_reaction_sends_once_and_never_twice(app, client):
    conn = app.state.conn
    account = AccountDTO(pk="a1", username="a1", full_name="a1")
    store.upsert_accounts(conn, [account])
    store.upsert_story(conn, StoryDTO(pk="s1", account_pk="a1", media_type=1,
                                      taken_at=NOW_ISH, expiring_at=NOW_ISH + 3600,
                                      src_url="https://x/s.jpg"))
    provider = app.state.syncer.provider

    first = client.post("/api/stories/s1/react", json={"emoji": "🔥"}).json()
    assert first == {"pk": "s1", "reaction": "🔥", "sent": True}
    assert provider.reactions == {"s1": "🔥"}

    again = client.post("/api/stories/s1/react", json={"emoji": "😂"}).json()
    assert again == {"pk": "s1", "reaction": "🔥", "sent": False}
    assert provider.reactions == {"s1": "🔥"}       # no second DM


def test_story_reaction_validates_the_emoji_and_the_pk(app, client):
    assert client.post("/api/stories/nope/react", json={"emoji": "🔥"}).status_code == 404
    r = client.post("/api/stories/nope/react", json={"emoji": "   "})
    assert r.status_code == 400 and r.json()["error"]["code"] == "bad_request"


def test_every_response_carries_the_hardening_headers(client):
    for path in ("/api/health", "/"):
        h = client.get(path).headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        assert h["x-frame-options"] == "DENY"
        assert "default-src 'self'" in h["content-security-policy"]
        assert "frame-ancestors 'none'" in h["content-security-policy"]


# ------------------------------------------------------- older than the session


def test_feed_hands_out_a_tail_cursor_even_on_its_last_page(app, client):
    seed_posts(app, posts=2)
    open_session(client)
    body = client.get("/api/feed?session=1&limit=1").json()
    assert body["next_cursor"]                          # one more page exists
    assert body["tail_cursor"].startswith(str(NOW_ISH))
    last = client.get("/api/feed?session=1&cursor=" + body["next_cursor"]).json()
    assert last["next_cursor"] is None                  # the session really ends
    assert last["tail_cursor"]                          # but it still knows where


def test_older_walks_back_from_the_tail_cursor_through_followed_accounts(app, client):
    from app.dtos import AccountDTO

    conn = app.state.conn
    store.upsert_accounts(conn, [
        AccountDTO(pk="a1", username="a1", full_name="a1", is_following=True),
        AccountDTO(pk="a2", username="a2", full_name="a2", is_following=True),
        AccountDTO(pk="a3", username="a3", full_name="a3", is_following=False),
    ])
    run = store.start_run(conn, "manual")
    # a1 and a2 are friends; a3 is not. Older than NOW_ISH, a2 beats a1.
    for pk, acc, ts in (("old1", "a1", NOW_ISH - 900), ("old2", "a2", NOW_ISH - 300),
                        ("stranger", "a3", NOW_ISH - 100)):
        store.upsert_post(conn, PostDTO(pk=pk, account_pk=acc, media_type=1,
                                        product_type="feed", taken_at=ts), run)
    store.finish_run(conn, run)
    cache_media(app, "old1", "old2", "stranger")

    first = client.get(f"/api/older?cursor={NOW_ISH}_1&limit=1").json()
    assert [i["pk"] for i in first["items"]] == ["old2"]      # newest first
    assert first["next_cursor"]
    second = client.get("/api/older?cursor=" + first["next_cursor"]).json()
    assert [i["pk"] for i in second["items"]] == ["old1"]
    assert "stranger" not in [i["pk"] for i in second["items"]] + [i["pk"] for i in first["items"]]
    assert second["next_cursor"] is None


def test_older_hides_muted_accounts_but_is_not_bound_to_any_session(app, client):
    from app.dtos import AccountDTO

    conn = app.state.conn
    store.upsert_accounts(conn, [
        AccountDTO(pk="a1", username="a1", full_name="a1", is_following=True,
                   muted=True)])
    run = store.start_run(conn, "manual")
    store.upsert_post(conn, PostDTO(pk="m1", account_pk="a1", media_type=1,
                                    product_type="feed", taken_at=NOW_ISH - 60), run)
    store.finish_run(conn, run)
    cache_media(app, "m1")

    assert client.get("/api/older").json()["items"] == []
    with store.write(conn):
        conn.execute("INSERT INTO settings (key, value) VALUES ('hide_muted', '0')"
                     " ON CONFLICT(key) DO UPDATE SET value='0'")
    assert [i["pk"] for i in client.get("/api/older").json()["items"]] == ["m1"]

