"""The browser provider, tested through a fake page.

No playwright, no network: `_call` only needs an object with `evaluate()` and a
context with `cookies()`, which is exactly the seam worth pinning down — the URL
it builds, the method it uses, and how it reports the two failure shapes that
matter (a challenge, and a login wall that answers 200 with HTML).
"""
from __future__ import annotations

import json

import pytest

from app.browser import CHALLENGE_MSG, NOT_LOGGED_IN, PARK_URL, BrowserProvider
from app.config import Config
from app.provider import ProviderError, SessionExpired


class FakePage:
    def __init__(self, status=200, body=None, final=None, raw=None,
                 prefetch=None, land=None):
        self.status, self.body, self.raw = status, body, raw
        self.final = final or "https://www.instagram.com/"
        self.url = "https://www.instagram.com/"
        self.prefetch = prefetch      # what a no-argument script returns
        self.land = land              # where a goto really ends up, after redirects
        self.calls: list[tuple[str, str]] = []
        self.gotos: list[str] = []
        self.clicks: list[tuple[int, int]] = []
        self.liked = False
        self.heart_missing_until = 0
        self.state_reads = 0
        self.mouse = FakeMouse(self)

    def wait_for_timeout(self, _ms):
        return None

    def evaluate(self, js, args=None):
        if "aria-label=\"Like\"" in js:          # the like-state script
            self.state_reads += 1
            if self.heart_missing_until and self.state_reads <= self.heart_missing_until:
                return None
            return {"label": "Unlike" if self.liked else "Like", "point": [10, 20]}
        if args is None:                         # a probe or a preload, no request
            return self.prefetch
        url, method, _body = args
        self.calls.append((url, method))
        text = self.raw if self.raw is not None else json.dumps(self.body or {})
        return [self.status, self.final, text]

    def goto(self, url, **_):
        self.gotos.append(url)
        self.url = self.land or url


class FakeMouse:
    def __init__(self, page):
        self.page = page

    def click(self, x, y):
        self.page.clicks.append((round(x), round(y)))
        self.page.liked = not self.page.liked


class FakeHeart:
    """`page.evaluate(_LIKE_STATE)` for a page whose heart is (or is not) there."""

    def __init__(self, page):
        self.page = page


class FakeCtx:
    def __init__(self, cookies):
        self._cookies = cookies

    def cookies(self):
        return self._cookies


class FakeConn:
    """Just enough for the permalink lookup."""

    def __init__(self, row=None):
        self.row = row

    def execute(self, _sql, _params):
        row = self.row
        return type("Cursor", (), {"fetchone": lambda self: row})()


def like_provider(page, **over):
    p = provider(page)
    p.conn = FakeConn({"code": "DfzvKLOEdYL", "permalink": None, **over})
    return p


def provider(page, uid="40660464"):
    cfg = Config.from_env({"DATA_DIR": "/tmp/bp", "PROVIDER": "browser",
                           "API_TOKEN": "t", "APP_PASSWORD": "p", "APP_SECRET": "s" * 32})
    p = BrowserProvider(cfg)
    p._page = page                                    # bypasses launch entirely
    p._ctx = FakeCtx([{"name": "ds_user_id", "value": uid}])
    return p


TIMELINE = {"feed_items": [{"media_or_ad": {
    "pk": "1", "code": "abc", "media_type": 1, "taken_at": 1_700_000_000,
    "user": {"pk": "42", "username": "u"},
    "image_versions2": {"candidates": [{"url": "https://scontent.cdninstagram.com/x.jpg"}]}}}],
    "next_max_id": "NEXT", "more_available": True}
# The home page's preload hands over bare media blobs, one per post.
FEED = [TIMELINE["feed_items"][0]["media_or_ad"]]


def test_the_timeline_is_read_off_the_pages_own_preload():
    """The REST timeline endpoint is gone, so a cycle reads the blob the home
    page itself ships — and parks the tab again instead of leaving it there."""
    page = FakePage(prefetch=FEED)
    p = provider(page)
    result = p.timeline_page(None)
    assert [i.pk for i in result.items] == ["1"]
    assert result.more_available is False           # one page is a cycle
    assert page.gotos[-1] == PARK_URL


def test_a_challenge_redirect_names_the_security_check():
    page = FakePage(final="https://www.instagram.com/challenge/?next=/")
    with pytest.raises(SessionExpired) as err:
        provider(page).story_tray()
    assert str(err.value) == CHALLENGE_MSG


def test_401_and_an_html_login_wall_both_mean_not_logged_in():
    with pytest.raises(SessionExpired):
        provider(FakePage(status=401)).story_tray()
    # A login wall answers 200 with HTML, which must not become a JSON traceback.
    with pytest.raises(SessionExpired) as err:
        provider(FakePage(status=200, raw="<html>login</html>")).story_tray()
    assert NOT_LOGGED_IN in str(err.value)


def test_other_errors_surface_as_provider_errors():
    with pytest.raises(ProviderError) as err:
        provider(FakePage(status=429)).story_tray()
    assert "429" in str(err.value)


def test_a_lock_from_a_previous_container_does_not_block_the_launch(tmp_path):
    """Container hostnames change on every deploy, so Chromium's own lock is
    stale by definition here. Leaving it means a 180 s launch timeout."""
    from app.browser import clear_stale_lock

    profile = tmp_path / "browser-profile"
    profile.mkdir()
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        (profile / name).write_text("someone-else")
    (profile / "Default").mkdir()
    assert sorted(clear_stale_lock(str(profile))) == [
        "SingletonCookie", "SingletonLock", "SingletonSocket"]
    assert (profile / "Default").is_dir()
    assert clear_stale_lock(str(profile)) == []          # idempotent


def test_every_call_lands_on_one_thread_even_from_another_one():
    """A like is served by a FastAPI worker thread while sync runs on its own.
    Playwright's sync API refuses to switch threads, so the proxy must pin it."""
    import threading

    from app.browser import ThreadProxy

    seen, lock = [], threading.Lock()

    class Target:
        def whoami(self, tag):
            with lock:
                seen.append((tag, threading.get_ident()))
            return tag

        def boom(self):
            raise ValueError("nope")

    proxy = ThreadProxy(Target)
    threads = [threading.Thread(target=lambda i=i: proxy.whoami(i)) for i in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(tag for tag, _ in seen) == [0, 1, 2, 3]
    assert len({ident for _, ident in seen}) == 1
    assert threading.get_ident() not in {ident for _, ident in seen}
    with pytest.raises(ValueError):
        proxy.boom()


def test_like_opens_the_post_and_clicks_the_real_heart():
    """The HTTP like routes are dead for web, so the write is the click."""
    page = FakePage()
    like_provider(page).like("4031773498854725131")
    # The post first, then the parked page: an idle tab must not keep the feed
    # rendering a video nobody can see.
    assert page.gotos == ["https://www.instagram.com/p/DfzvKLOEdYL/",
                          "https://www.instagram.com/robots.txt"]
    assert page.clicks == [(10, 20)]
    assert page.liked is True


def test_liking_something_already_liked_does_not_click_again():
    page = FakePage()
    page.liked = True
    like_provider(page).like("1")
    assert page.clicks == []                       # idempotent, no double tap


def test_unlike_clicks_only_when_the_heart_is_filled():
    page = FakePage()
    page.liked = True
    like_provider(page).unlike("1")
    assert page.clicks == [(10, 20)] and page.liked is False
    page.clicks.clear()
    like_provider(page).unlike("1")                # already empty: nothing to do
    assert page.clicks == []


def test_a_missing_heart_is_an_error_not_a_silent_success(monkeypatch):
    monkeypatch.setattr("app.browser.time.sleep", lambda _s: None)
    page = FakePage()
    page.heart_missing_until = 10_000              # page never hydrates
    with pytest.raises(ProviderError) as err:
        like_provider(page).like("1")
    assert "no like button" in str(err.value)


def test_a_like_that_does_not_stick_is_reported(monkeypatch):
    monkeypatch.setattr("app.browser.time.sleep", lambda _s: None)
    page = FakePage()
    p = like_provider(page)
    p.like_timeout = 0
    page.mouse.click = lambda x, y: None           # click does nothing
    with pytest.raises(ProviderError) as err:
        p.like("1")
    assert "did not register" in str(err.value)


def test_a_post_without_a_permalink_cannot_be_liked():
    p = like_provider(FakePage(), code=None)
    with pytest.raises(ProviderError):
        p.like("1")
