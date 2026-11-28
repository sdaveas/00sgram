"""P6 — the live pass for the 2x2 grid, at two small-phone sizes.

Engine: Chromium with `channel="chrome"`. The Playwright-bundled browsers are
not downloaded on this machine, so the pass drives the installed Google Chrome.

Session fixture: the deck opens each visit with a 24-hour window (`views.js`),
which today holds a handful of posts — one grid page, nothing to flip. The pass
therefore opens the device's own session first (`POST /api/sessions`, no `from`
filter: the whole unseen archive) and then loads `#/browse`, whose mount adopts
that session. A fixture only; no application code is touched.

Leaves the database as it found it: every pk this pass marked seen is unseen
again at the end, and the unread counter is asserted back to its start value.

    ~/venvs/00sgram/bin/python tests/live_grid.py
"""
import json
import os
import pathlib
import sqlite3
import sys

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHOTS = str(ROOT / "docs" / "shots")
DB_FILE = ROOT / "data" / "00sgram.sqlite3"


def _env(key, default=""):
    if os.environ.get(key):
        return os.environ[key]
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(key + "="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return default


BASE = _env("APP_BASE", "http://127.0.0.1:8099")
PASSWORD = _env("APP_PASSWORD")

SIZES = [(390, 844, "390"), (320, 568, "320")]

fails = []
seen_bodies = []          # every `{pks}` body this pass put on the wire


def ok(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails.append(msg)


# ---------------------------------------------------------------- the wire

def watch(page, sink):
    """Every POST /api/posts/seen this page sends, in order, as a pk list."""
    def on_request(r):
        if r.method == "POST" and r.url.endswith("/api/posts/seen"):
            try:
                pks = json.loads(r.post_data or "{}").get("pks") or []
            except ValueError:
                pks = []
            sink.append(pks)
            seen_bodies.append(pks)
    page.on("request", on_request)


# ------------------------------------------------------------- the browser

def sign_in(page, seed=False):
    page.goto(BASE + "/login")
    code = page.evaluate("""async pw => (await fetch('/login', {method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({password: pw})})).status""", PASSWORD)
    ok(code == 200, f"login answered {code}")
    if not seed:
        return
    made = page.evaluate("""async () => {
      const r = await fetch('/api/sessions', {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({mode: 'unseen'})});
      if (!r.ok) return {ok: false, status: r.status};
      const b = await r.json();
      return {ok: true, id: b.session, n: b.items.length};
    }""")
    ok(bool(made.get("ok")), f"session fixture opened ({made})")


def status(page):
    return page.evaluate("""async () => (await (await fetch('/api/status',
      {credentials: 'same-origin'})).json())""")


def open_deck(page):
    page.goto(BASE + "/#/browse")
    page.wait_for_selector(".browse .bcard", timeout=20000)
    page.wait_for_timeout(300)


def grid_state(page):
    return page.evaluate("""() => { const g = document.querySelector('.bgrid');
      return g ? {top: g.scrollTop, h: g.clientHeight,
                  pages: g.querySelectorAll('.bpage').length} : null; }""")


def grid_page_slots(page, index):
    return page.evaluate("""i => { const g = document.querySelector('.bgrid');
      const p = [...g.querySelectorAll('.bpage')][i]; if (!p) return null;
      return [...p.querySelectorAll('.bslot[data-pk]')].map(s => {
        const r = s.getBoundingClientRect();
        return {pk: s.dataset.pk, x: r.left + r.width / 2, y: r.top + r.height / 2};
      }); }""", index)


def goto_page_with(page, pk, max_pages=12):
    """Walk to the page holding `pk` and return its slot, on the glass.

    Only the current page's slots are read: the pages above and below are
    painted too, and a tile below the fold is a click into nothing.
    """
    go_home(page)
    for _ in range(max_pages):
        slots = grid_page_slots(page, at(page)) or []
        here = [s for s in slots if s["pk"] == pk]
        if here:
            return here[0]
        page.keyboard.press("ArrowDown")
        settle(page, 500)
    return None



def at(page):
    """The page index the grid is on, from the offset."""
    st = grid_state(page)
    return round(st["top"] / (st["h"] or 1))


def settle(page, ms=700):
    """Let the grid's own 150 ms quiet timer and a dwell do their work."""
    page.wait_for_timeout(ms)


def go_home(page):
    page.keyboard.press("Home")
    page.wait_for_function("() => (document.querySelector('.bgrid')||{}).scrollTop < 1",
                           timeout=3000)
    settle(page, 500)


# ------------------------------------------------------------- the fixture

def feed_types(page):
    """pk -> is the first resource a film. Read from the session's own feed."""
    return page.evaluate("""async () => {
      const s = await (await fetch('/api/sessions/current', {credentials: 'same-origin'})).json();
      if (!s) return {};
      const out = {};
      let cursor = null;
      for (;;) {
        const q = '/api/feed?session=' + s.id + '&limit=20'
          + (cursor ? '&cursor=' + encodeURIComponent(cursor) : '');
        const b = await (await fetch(q, {credentials: 'same-origin'})).json();
        for (const it of b.items) out[it.pk] = ((it.resources || [])[0] || {}).type === 'video';
        cursor = b.next_cursor;
        if (!cursor) return out;
      }
    }""")


# ----------------------------------------------------------------- restore

def restore(pks):
    """Unsee every pk this pass marked.

    The house pattern calls `POST /api/posts/{pk}/unsee`; that route is not in
    this build (`app/main.py` answers 404), so when the API refuses, the same
    update is made on the database file: these pks were unseen when the pass
    read them, so their `seen_at`/`seen_session` go back to NULL.
    """
    pks = sorted(set(pks))
    if not pks:
        return 0
    via = 0
    for pk in pks:
        if page_restore(pk) == 200:
            via += 1
        else:
            break
    print(f"     /api/posts/<pk>/unsee: {via} of {len(pks)} restored through the API")
    if via < len(pks):
        conn = sqlite3.connect(DB_FILE, timeout=10)
        try:
            with conn:
                conn.executemany(
                    "UPDATE posts SET seen_at=NULL, seen_session=NULL WHERE pk=?",
                    [(pk,) for pk in pks])
        finally:
            conn.close()
        print(f"     {len(pks)} pk(s) unseen in the database file instead")
    return len(pks)


def page_restore(pk):
    """The API call, on whichever page is on the wire (module-level closure)."""
    return _live_page.evaluate("""async pk => (await fetch(
      '/api/posts/' + encodeURIComponent(pk) + '/unsee',
      {method: 'POST', credentials: 'same-origin'})).status""", pk)


_live_page = None


# ------------------------------------------------------------------- checks

def check_grid_shots(page, tag):
    """1, 2, 10: four stills, nothing overflowing, and the shot of the grid."""
    go_home(page)
    page.wait_for_function("""() => { const p = document.querySelector('.bgrid .bpage');
      if (!p) return false;
      const s = [...p.querySelectorAll('.bslot[data-pk]')];
      return s.length === 4 && s.every(x => { const i = x.querySelector('img.bmedia');
        return i && i.complete && i.naturalWidth > 0; }); }""", timeout=15000)
    m = page.evaluate("""() => { const g = document.querySelector('.bgrid');
      const p = g.querySelector('.bpage');
      const s = [...p.querySelectorAll('.bslot[data-pk]')];
      return {top: g.scrollTop, slots: s.length,
              pks: s.map(x => x.dataset.pk),
              imgs: s.map(x => { const i = x.querySelector('img.bmedia');
                                return i ? i.naturalWidth : 0; }),
              fit: s.map(x => { const i = x.querySelector('img.bmedia');
                                return i ? getComputedStyle(i).objectFit : ''; }),
              videos: g.querySelectorAll('video').length}; }""")
    ok(m["slots"] == 4, f"{tag} the page on the glass has four tiles ({m['slots']})")
    ok(all(wd > 0 for wd in m["imgs"]),
       f"{tag} every tile is a decoded still (naturalWidth {m['imgs']})")
    ok(set(m["fit"]) == {"contain"},
       f"{tag} every still fits its quarter whole (object-fit {m['fit']})")
    ok(m["videos"] == 0, f"{tag} the grid holds no <video> ({m['videos']})")

    ov = page.evaluate("""() => { const g = document.querySelector('.bgrid');
      const vw = window.innerWidth, bad = [];
      for (const el of g.querySelectorAll('.bpage, .bslot')) {
        const r = el.getBoundingClientRect();
        if (r.left < -0.5 || r.right > vw + 0.5)
          bad.push([el.className, Math.round(r.left), Math.round(r.right)]);
      }
      return {bad, sw: g.scrollWidth, cw: g.clientWidth, vw,
              n: g.querySelectorAll('.bslot').length}; }""")
    ok(not ov["bad"], f"{tag} every page and slot fits {ov['vw']}px "
                      f"({ov['n']} slots; over: {ov['bad'][:3]})")
    ok(ov["sw"] <= ov["cw"] + 1,
       f"{tag} no sideways overflow (scrollWidth {ov['sw']} <= {ov['cw']} + 1)")

    page.screenshot(path=f"{SHOTS}/grid-{tag}.png")
    print(f"     {tag} shot: docs/shots/grid-{tag}.png")
    return m


ALBUM_AT_CURRENT = """() => { const g = document.querySelector('.bgrid');
  const p = [...g.querySelectorAll('.bpage')][Math.round(g.scrollTop / g.clientHeight)];
  if (!p) return null;
  for (const s of p.querySelectorAll('.bslot[data-pk]')) {
    const strip = s.querySelector('.bslot-pics');
    if (strip && strip.querySelectorAll('.bslot-pic').length > 1) {
      const r = s.getBoundingClientRect();
      return {pk: s.dataset.pk, pics: strip.querySelectorAll('.bslot-pic').length,
              x: r.left + r.width / 2, y: r.top + r.height / 2, w: strip.clientWidth};
    }
  }
  return null; }"""


def find_album(page):
    st = grid_state(page)
    for _ in range(max(1, st["pages"])):
        found = page.evaluate(ALBUM_AT_CURRENT)
        if found:
            return found
        page.keyboard.press("ArrowDown")
        settle(page, 500)
    return None


def walk_album(page, found):
    """Wheel one picture right on a tile's album and stamp the strip node."""
    page.mouse.move(found["x"], found["y"])
    page.mouse.wheel(240, 0)
    try:
        page.wait_for_function("""pk => { const s = document.querySelector(
            '.bslot[data-pk="' + pk + '"] .bslot-pics');
          return !!s && s.scrollLeft > 0; }""", arg=found["pk"], timeout=3000)
    except Exception:
        pass
    left = page.evaluate("""pk => { const s = document.querySelector(
        '.bslot[data-pk="' + pk + '"] .bslot-pics');
      return s ? s.scrollLeft : -1; }""", found["pk"])
    page.evaluate("""pk => { const s = document.querySelector(
        '.bslot[data-pk="' + pk + '"] .bslot-pics');
      if (s) s.dataset.mark = '1'; }""", found["pk"])
    return left


def flip_away_and_back(page):
    before = grid_state(page)
    page.keyboard.press("ArrowDown")
    page.wait_for_function("t => ((document.querySelector('.bgrid')||{}).scrollTop||0) > t + 1",
                           arg=before["top"], timeout=3000)
    settle(page, 800)
    page.keyboard.press("ArrowUp")
    page.wait_for_function("t => Math.abs(((document.querySelector('.bgrid')||{}).scrollTop||0)"
                           " - t) < 2", arg=before["top"], timeout=3000)
    settle(page, 700)
    return page.evaluate("""() => { const s = document.querySelector(
        '.bgrid .bslot-pics[data-mark]');
      return s ? {pk: s.closest('.bslot').dataset.pk, left: s.scrollLeft} : null; }""")


def marks_state(page, pk):
    """One dot per picture, exactly one lit — and which one."""
    return page.evaluate("""pk => { const s = document.querySelector(
        '.bslot[data-pk="' + pk + '"]');
      const d = [...s.querySelectorAll('.mb-mark')];
      return {n: d.length, pics: s.querySelectorAll('.bslot-pic').length,
              lit: d.reduce((acc, x, k) => x.classList.contains('is-on')
                   ? [...acc, k] : acc, [])}; }""", pk)


def check_marks(page, tag):
    """The tile says how many posts it holds, and the swipe moves the light."""
    found = find_album(page)
    ok(found is not None, f"{tag} a tile with more than one picture was found")
    if not found:
        return
    m0 = marks_state(page, found["pk"])
    page.evaluate("""pk => { const s = document.querySelector(
        '.bslot[data-pk="' + pk + '"] .bslot-pics');
      if (s) s.scrollLeft = 0; }""", found["pk"])
    settle(page, 400)
    m0 = marks_state(page, found["pk"])
    ok(m0["n"] == m0["pics"] > 1 and m0["lit"] == [0],
       f"{tag} the tile shows one mark per picture, first lit "
       f"({m0['n']} marks, {m0['pics']} pictures, lit {m0['lit']})")
    left = walk_album(page, found)
    settle(page, 400)
    m1 = marks_state(page, found["pk"])
    ok(len(m1["lit"]) == 1 and m1["lit"][0] > 0,
       f"{tag} the swipe lit the next mark (scrollLeft {left} of "
       f"{found['w']}px, lit {m1['lit']} of {m1['n']})")
    # A mouse cannot wheel sideways without Shift, so the tile takes a drag —
    # and the click that ends one must not open the post.
    page.mouse.move(found["x"] - 40, found["y"])
    page.mouse.down()
    for dx in range(-40, 141, 20):
        page.mouse.move(found["x"] + dx, found["y"])
        page.wait_for_timeout(20)
    page.mouse.up()
    settle(page, 600)
    m2 = marks_state(page, found["pk"])
    still = page.evaluate("() => !!document.querySelector('.bgrid')")
    ok(m2["lit"] == [0] and still,
       f"{tag} a mouse drag swiped back to the first picture, without opening "
       f"the post (lit {m2['lit']}, grid up {still})")


def check_album_survives(page, tag):
    """3: a tile's album position survives a page settle (same node)."""
    found = find_album(page)
    ok(found is not None, f"{tag} a tile with more than one picture was found")
    if not found:
        return
    before_pages = grid_state(page)["pages"]
    left = walk_album(page, found)
    ok(left > 0, f"{tag} the wheel moved the album (scrollLeft {left} of a "
                 f"{found['w']}px picture, wheel was 240)")
    after = flip_away_and_back(page)
    pages_now = grid_state(page)["pages"]
    ok(after is not None and after["pk"] == found["pk"],
       f"{tag} the album strip is the same node after the settle "
       f"(mark {'found' if after else 'gone'}; pages {before_pages} -> {pages_now})")
    ok(bool(after) and after["left"] > 0,
       f"{tag} the album stayed where the wheel left it "
       f"(scrollLeft {left} -> {after['left'] if after else None})")


def check_album_control(page, tag):
    """Control for 3: once the run has stopped growing, a settle keeps the strip.

    Same steps as `check_album_survives`, run after the unseen batch has landed,
    so the two results name the boundary: it is the shell rebuild that resets
    the albums, not the settle itself.
    """
    found = find_album(page)
    if not found:
        print(f"     {tag} control: no multi-picture tile on this page")
        return
    before_pages = grid_state(page)["pages"]
    left = walk_album(page, found)
    after = flip_away_and_back(page)
    ok(bool(after) and after["pk"] == found["pk"] and after["left"] > 0,
       f"{tag} control: with the run fully loaded ({before_pages} pages) the "
       f"album survives a settle (mark {'found' if after else 'gone'}, "
       f"scrollLeft {left} -> {after['left'] if after else None})")


def check_flips(page, tag):
    """4: a page is one glass; End is the tail; Home is the top."""
    st = grid_state(page)
    page.keyboard.press("ArrowDown")
    page.wait_for_function("t => ((document.querySelector('.bgrid')||{}).scrollTop||0) > t + 1",
                           arg=st["top"], timeout=3000)
    settle(page, 700)
    nxt = grid_state(page)
    delta = nxt["top"] - st["top"]
    ok(abs(delta - st["h"]) <= 2,
       f"{tag} ArrowDown moved exactly one glass ({delta} of {st['h']})")

    last = None
    for _ in range(8):
        page.keyboard.press("End")
        settle(page, 700)
        last = page.evaluate("""() => { const g = document.querySelector('.bgrid');
          const ps = [...g.querySelectorAll('.bpage')];
          const p = ps[ps.length - 1];
          return {pages: ps.length, top: g.scrollTop, h: g.clientHeight,
                  tail: !!p.querySelector('.bslot.is-tail'),
                  older: !!p.querySelector('.bslot.is-tail [data-act=older]'),
                  done: !!p.querySelector('.bslot.is-tail .bdone'),
                  atEnd: Math.abs(g.scrollTop - (ps.length - 1) * g.clientHeight) <= 2}; }""")
        if last["tail"] and last["older"]:
            break
    ok(last["pages"] >= 2 and last["atEnd"],
       f"{tag} End landed on the last page ({last['pages']} pages, "
       f"scrollTop {last['top']} of {(last['pages'] - 1) * last['h']})")
    ok(last["tail"] and last["older"],
       f"{tag} the last page carries the tail with the older press "
       f"(tail {last['tail']}, older {last['older']})")
    go_home(page)
    ok(grid_state(page)["top"] < 1, f"{tag} Home returned to the first page")


def check_tap(page, tag):
    """5: a real click on a tile opens that post at 1x."""
    first = (grid_page_slots(page, 0) or [None])[0]
    ok(first is not None, f"{tag} the first page has a tile to tap")
    if not first:
        return None
    page.mouse.click(first["x"], first["y"])
    page.wait_for_function("() => !document.querySelector('.bgrid')", timeout=4000)
    settle(page, 700)
    card = page.evaluate("""() => { const st = document.querySelector('.bstage');
      const h = st.clientHeight || 1, i = Math.round(st.scrollTop / h);
      const s = [...st.querySelectorAll('.bslide')][i];
      const c = s && s.querySelector('.bcard'), r = c && c.getBoundingClientRect();
      return {idx: i, top: st.scrollTop, h,
              pk: s ? s.dataset.pk : null, card: !!c,
              vis: !!r && r.width > 0 && r.height > 0
                   && getComputedStyle(s).visibility !== 'hidden'}; }""")
    ok(card["vis"] and card["card"],
       f"{tag} the 1x card is visible under the returned deck")
    ok(card["pk"] == first["pk"],
       f"{tag} the tap opened its own post (tapped {first['pk']}, card {card['pk']}, "
       f"index {card['idx']})")
    return card


def check_film_sound(page, tag, types):
    """6: a film at 1x plays with sound; nothing in the grid ever does."""
    films = sorted(pk for pk, is_film in types.items() if is_film)
    if not films:
        print(f"     {tag} no film in this session; 6 was not measurable")
        return None
    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    # An Instagram CDN link expires; the media route answers 404 when it has,
    # and the card then shows its own "the film did not open" sentence. Only a
    # film whose bytes still serve can answer this check, so the dead links are
    # named and skipped instead of failing the requirement.
    playable, dead = [], []
    for pk in films:
        code = page.evaluate("""async pk => (await fetch(
          '/api/media/post/' + encodeURIComponent(pk) + '/0?size=f',
          {headers: {'Range': 'bytes=0-1'},
           credentials: 'same-origin'})).status""", pk)
        (playable if code in (200, 206) else dead).append(pk)
    if dead:
        print(f"     {tag} film link(s) dead upstream, not measured: {dead}")
    ok(bool(playable), f"{tag} a film's bytes still serve "
                       f"({len(playable)} of {len(films)}; {dead} answered 404)")
    if not playable:
        return None
    hit = None
    for pk in playable:
        hit = goto_page_with(page, pk)
        if hit:
            break
    ok(hit is not None, f"{tag} a playable film tile was found in the grid")
    if not hit:
        return None
    page.mouse.click(hit["x"], hit["y"])
    page.wait_for_function("() => !document.querySelector('.bgrid')", timeout=4000)
    settle(page, 700)
    here = deck_state(page)
    ok(here["pk"] == hit["pk"],
       f"{tag} the film tile opened its own post "
       f"(tapped {hit['pk']}, card {here['pk']})")
    page.wait_for_timeout(1500)
    v = page.evaluate("""pk => { const s = document.querySelector(
        '.bstage .bslide[data-pk="' + pk + '"]');
      const v = s && s.querySelector('.bcard video');
      if (!v) return null;
      return {paused: v.paused, muted: v.muted, volume: v.volume,
              readyState: v.readyState, t: v.currentTime,
              src: !!(v.currentSrc || v.getAttribute('src')),
              err: v.error ? v.error.code : 0,
              controls: v.hasAttribute('controls')}; }""", hit["pk"])
    ok(bool(v), f"{tag} the film card carries a <video>")
    if not v:
        return None
    print(f"     {tag} film {hit['pk']}: paused={v['paused']} muted={v['muted']} "
          f"volume={v['volume']} readyState={v['readyState']} t={v['t']:.2f} "
          f"src={v['src']} err={v['err']}")
    ok(v["src"] and v["readyState"] >= 2, f"{tag} the film's own bytes are loaded "
       f"(readyState {v['readyState']}, src {v['src']})")
    ok(v["paused"] is False, f"{tag} the tapped film is playing (paused {v['paused']})")
    ok(v["muted"] is False, f"{tag} the tapped film has sound (muted {v['muted']})")
    return hit["pk"]


def deck_state(page):
    return page.evaluate("""() => { const st = document.querySelector('.bstage');
      const h = st.clientHeight || 1, i = Math.round(st.scrollTop / h);
      const s = [...st.querySelectorAll('.bslide')][i];
      return {idx: i, top: st.scrollTop, pk: s ? s.dataset.pk : null}; }""")


def note_toggle_target(page, tag, idx_before, pk_before):
    """What 2x/1x does from a card that is not its page's top-left. Reporting
    only: R3 and acceptance 4 say the return is the page's top-left item, which
    is what this measures; the brief's step 7 asks for the same card, and the
    two disagree for every card that is not first on its page."""
    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    settle(page, 500)
    pg = at(page)
    slots = grid_page_slots(page, pg) or []
    leader = slots[0]["pk"] if slots else None
    page.click("[data-act=zoom]")
    page.wait_for_function("() => !document.querySelector('.bgrid')", timeout=4000)
    settle(page, 900)
    back = deck_state(page)
    print(f"     {tag} note: 2x/1x from card {idx_before} ({pk_before}) returned to "
          f"index {back['idx']} ({back['pk']}), the top-left of page {pg} ({leader}) "
          f"— R3's rule, so the brief's 'same card' cannot hold from a non-leader card")


def check_round_trip(page, tag):
    """7: 2x then 1x, without a tap, comes back to the card it left."""
    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    settle(page, 500)
    pg = at(page)
    slots = grid_page_slots(page, pg) or []
    leader = slots[0] if slots else None
    ok(leader is not None, f"{tag} the grid page on the glass has a top-left tile")
    if not leader:
        return
    # Stand on the page's top-left post: that is the card R3 says 1x comes back
    # to, so the round trip can be measured without the two rules disagreeing.
    page.mouse.click(leader["x"], leader["y"])
    page.wait_for_function("() => !document.querySelector('.bgrid')", timeout=4000)
    settle(page, 900)
    before = deck_state(page)
    ok(before["pk"] == leader["pk"],
       f"{tag} the deck stands on the grid page's top-left "
       f"(index {before['idx']}, {before['pk']})")
    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    settle(page, 500)
    page.click("[data-act=zoom]")              # 1x, without tapping a tile
    page.wait_for_function("() => !document.querySelector('.bgrid')", timeout=4000)
    settle(page, 900)
    back = deck_state(page)
    ok(back["idx"] == before["idx"],
       f"{tag} 2x then 1x kept the deck index ({before['idx']} -> {back['idx']})")
    ok(back["pk"] == before["pk"],
       f"{tag} 2x then 1x kept the card ({before['pk']} -> {back['pk']})")


def check_dwell(page, tag):
    """8: a page that stays marks its four, in one POST."""
    before = status(page)["posts"]["unseen"]
    mark = len(seen_bodies)
    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    go_home(page)
    page.keyboard.press("ArrowDown")
    page.wait_for_function("() => ((document.querySelector('.bgrid')||{}).scrollTop||0) > 1",
                           timeout=3000)
    settle(page, 400)
    slots = grid_page_slots(page, at(page)) or []
    ok(len(slots) == 4, f"{tag} dwell page holds four unseen posts ({len(slots)})")
    page.wait_for_timeout(1300)            # VIEW_MS is 1000; 1.3 s is "stayed"
    page.wait_for_timeout(3000)            # the seen queue flushes two seconds after the mark
    bodies = seen_bodies[mark:]
    ok(len(bodies) == 1, f"{tag} the dwell made exactly one POST ({len(bodies)})")
    body = bodies[0] if bodies else []
    ok(len(body) == 4, f"{tag} that POST carried four pks ({len(body)}: {body})")
    want = [s["pk"] for s in slots]
    ok(sorted(body) == sorted(want),
       f"{tag} the four are the page's own ({sorted(body)} vs {sorted(want)})")
    after = status(page)["posts"]["unseen"]
    print(f"     {tag} unread across the dwell: {before} -> {after} (delta {after - before})")


def check_fast_flips(page, tag):
    """9: pages flipped past in ~300 ms mark nothing."""
    go_home(page)
    pages = grid_state(page)["pages"]
    if pages < 4:
        print(f"     {tag} only {pages} pages in this session; the fast flip "
              f"was not measurable (needs 4)")
        return
    mark = len(seen_bodies)
    for _ in range(3):
        page.keyboard.press("ArrowDown")
        page.wait_for_timeout(300)         # a flip, not a stay: well under VIEW_MS
    settle(page, 500)
    # A press can be dropped (`goPage` seeks from a stale offset mid-scroll), so
    # the pages abandoned are the ones actually passed, not the ones asked for.
    landing = at(page)
    page.wait_for_timeout(1200)            # the window the brief names
    quick = seen_bodies[mark:]
    ok(not quick, f"{tag} no seen POST within 1.2 s of three flips at 300 ms "
                  f"(landed on page {landing}; {len(quick)} arrived)")
    # The 1.2 s window is shorter than the queue's own 2 s flush, so the honest
    # check is the whole flight: the pages flipped past must never post. The
    # page it stopped on may: it stayed there.
    abandoned = []
    for i in range(1, landing):
        abandoned += [s["pk"] for s in (grid_page_slots(page, i) or [])]
    page.wait_for_timeout(2200)
    late = seen_bodies[mark:]
    marked = [pk for body in late for pk in body]
    leaked = sorted(set(marked) & set(abandoned))
    ok(not leaked, f"{tag} the pages flipped past were never marked "
                   f"(abandoned {len(abandoned)} pks, leaked {leaked}; "
                   f"{len(late)} POST(s) in 3.4 s, carrying {len(marked)} pks)")


# ------------------------------------------------------------------ restore

def unsee_all(page, pks, tag, before):
    global _live_page
    _live_page = page
    n = restore(pks)
    page.wait_for_timeout(300)
    after = status(page)["posts"]["unseen"]
    ok(after == before, f"{tag} unread restored ({before} -> {after}, {n} pks unseen)")


# --------------------------------------------------------------------- run

def run_size(browser, w, h, tag):
    ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=True,
                              has_touch=True, device_scale_factor=2)
    ctx.add_init_script("try { localStorage.setItem('00sgram.muted', '0'); } catch (e) {}")
    page = ctx.new_page()
    seen = []
    watch(page, seen)
    sign_in(page, seed=True)
    before = status(page)["posts"]["unseen"]
    print(f"     {tag} unread at start: {before}")

    open_deck(page)
    # The deck's own card marks itself; let that one POST land, so the dwell
    # below is measured on its own.
    page.wait_for_timeout(2600)
    check_dwell(page, tag)
    check_fast_flips(page, tag)
    page.wait_for_timeout(2400)          # anything still queued flushes now

    # Part 2 measures the same archive, so the posts part 1 marked go back to
    # unseen now: otherwise the films that were just watched are no longer in
    # the next session and step 6 loses its candidates. The final restore below
    # repeats this harmlessly, and its counter is the real proof.
    global _live_page
    _live_page = page
    restore([pk for body in seen for pk in body])

    # A second device, so steps 1-7 see the archive as it stood.
    ctx.close()

    ctx = browser.new_context(viewport={"width": w, "height": h}, is_mobile=True,
                              has_touch=True, device_scale_factor=2)
    ctx.add_init_script("try { localStorage.setItem('00sgram.muted', '0'); } catch (e) {}")
    page = ctx.new_page()
    watch(page, seen)
    sign_in(page, seed=True)
    open_deck(page)
    types = feed_types(page)

    page.click("[data-act=zoom]")
    page.wait_for_selector(".bgrid", state="attached", timeout=5000)
    settle(page, 400)
    check_grid_shots(page, tag)
    check_album_survives(page, tag)
    check_marks(page, tag)
    check_album_control(page, tag)
    go_home(page)
    check_flips(page, tag)
    card = check_tap(page, tag)
    if card:
        film = check_film_sound(page, tag, types)
        if film:
            here = deck_state(page)
            note_toggle_target(page, tag, here["idx"], here["pk"])
            check_round_trip(page, tag)
            if tag == "390":
                page.screenshot(path=f"{SHOTS}/grid-1x-390.png")
                print("     shot: docs/shots/grid-1x-390.png")
    page.wait_for_timeout(2600)          # the last marks flush on the wire
    unsee_all(page, [pk for body in seen for pk in body], tag, before)
    ctx.close()


with sync_playwright() as p:
    browser = p.chromium.launch(channel="chrome")
    print(f"     engine: Chromium {browser.version} (channel=chrome)")
    for w, h, tag in SIZES:
        run_size(browser, w, h, tag)
    browser.close()

print("\nFAILED: " + "; ".join(fails) if fails else "\nall ok")
sys.exit(1 if fails else 0)
