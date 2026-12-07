"""Step 3 checks: the static UI is served, and the parts that have bitten us
before stay fixed. No browser here; these are the cheap invariants.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from tests.test_api import make_config


@pytest.fixture()
def client(tmp_path):
    return TestClient(create_app(make_config(tmp_path)))


def test_index_is_public_and_uncached(client):
    r = client.get("/")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-cache"
    assert "/static/app.js" in r.text


def test_static_js_is_served_uncached(client):
    for name in ("app.js", "views.js", "style.css"):
        r = client.get(f"/static/{name}")
        assert r.status_code == 200, name
        # No-cache means revalidate: a redeploy must not run stale JS.
        assert r.headers["cache-control"] == "no-cache", name


def test_grid_paint_key_covers_a_story_tiles_changing_content(client):
    """A pending story that finishes is still the same pk. With pks alone the 2x2
    page memoised its "loading" tile and never repainted it."""
    js = client.get("/static/browse.js").text
    assert 'it.pending ? "p"' in js
    assert "S.stories[it.account_pk]?.state" in js


def test_grid_fills_its_runway_in_one_repaint(client):
    """A batch per repaint made the tail pop card at a time, and pages of posts
    this session already read made it look stuck. One fill, one repaint."""
    js = client.get("/static/browse.js").text
    assert 'hide_seen: "1"' in js
    assert "async function fillGrid" in js
    assert "if (G.open && paint) refreshGrid();" in js


def test_static_assets_carry_their_contract(client):
    """The invariants a redeploy must not quietly drop. Per-view contracts are
    tested next to the views; this is only what the shell and the CSS owe."""
    app_js = client.get("/static/app.js").text
    assert "flushSeen" in app_js              # seen-state is flushed in batches
    # Resume must not be undone by a remembered scroll offset, and it must live
    # in app.js: an inline <script> is blocked by the CSP and fails silently.
    assert 'history.scrollRestoration = "manual"' in app_js
    assert "<script>" not in client.get("/").text

    css = client.get("/static/style.css").text
    # iOS: no rubber-banding or edge-back, and the home bar must not eat the
    # view. 44px is the smallest target a thumb hits.
    for marker in ("touch-action: none", "overscroll-behavior: none",
                   "100dvh", "min-height: 44px"):
        assert marker in css, marker


def test_grid_is_the_whole_deck_not_posts_only(client):
    """2× is a layout, not a filter: the same cards, N×M at a time.

    Stories used to be dropped from the grid (`S.items.filter(kind !== "story")`),
    so the same account saw 82 posts in 2× and 82 posts + 105 stories in 1×.
    """
    browse_js = client.get("/static/browse.js").text
    for marker in ("const GRID = { cols:", "const SLOTS = GRID.cols * GRID.rows",
                   "const gridItems = () => S.items",
                   "function reachPage", "function storySlotHTML",
                   "if (it.kind === \"story\" && it.pending)",
                   # the chosen layout outlives the mount, but unmounting must
                   # not overwrite it
                   'const GRID_KEY = "00sgram.grid"', "function rememberGrid",
                   "function gridIcon", "CARD_ICON"):
        assert marker in browse_js, marker
    assert "postList" not in browse_js      # the old posts-only projection
    css = client.get("/static/style.css").text
    for marker in ("repeat(var(--bcols, 2), 1fr)", "repeat(var(--brows, 2), 1fr)"):
        assert marker in css, marker


def test_like_is_one_heart_with_two_states(client):
    """A like must be visible after a reload, so the state comes from the item,
    not from a class the last tap happened to leave behind."""
    browse_js = client.get("/static/browse.js").text
    for marker in ("function likeHTML", 'data-act="like"', "function toggleLike",
                   "aria-pressed", "/like`", "G_HEART_ON"):
        assert marker in browse_js, marker
    # the grid draws the same heart; a tile tap on it must not open the card
    for marker in ('${it.kind === "story" ? "" : likeHTML(it)}',
                   'S.items.find(x => x.pk === like.dataset.pk)',
                   "function storyHeartHTML", "function likeStory",
                   'data-act="story-like"'):
        assert marker in browse_js, marker
    css = client.get("/static/style.css").text
    for marker in (".blike.is-liked", ".bslot > .blike", ".blike.is-overlay"):
        assert marker in css, marker


def test_static_is_public_but_api_is_not(client):
    anon = TestClient(client.app)
    assert anon.get("/static/app.js").status_code == 200
    assert anon.get("/api/status").status_code == 401
