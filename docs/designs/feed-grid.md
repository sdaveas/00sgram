# Feed grid (1× → 2×) — design, part A: the view

Companion requirements: `docs/requirements/feed-grid.md`. Part B (the dwell that
marks four seen — R9, R10) is `docs/designs/feed-grid-seen.md`; it depends on this
document and changes nothing here.

**Why this is split.** Goldfish round 2 still returned blocking items against one
document covering both the view and the seen semantics. The rule for that outcome
is "split it, do not keep polishing". The split is by risk: everything here is a
rendering/geometry problem that a harness can prove; R9/R10 are a *semantics*
change (four posts become seen at once) that needs its own proof and can ship
after the view is green. Nothing in this document marks a post seen.

Round-1 and round-2 findings are closed by construction below; the closure table
at the end names each one so the next session can check it.

## Problem

The deck is one card per screen because the browser says so: `style.css:163`
(`.bstage` = `scroll-snap-type:y mandatory`) and `.bslide` (`height:100%;
scroll-snap-align:start; scroll-snap-stop:always`). The deck reads its position
back out of that (`indexAt()`, `browse.js:1025`) and everything follows from
`activate()` on settle. A 2×2 view is a second way to read the same array, not a
new way to scroll the deck.

Today, seeing four posts costs four swipes, each laying out a card, binding a
transport and possibly starting a film.

## Technical Plan

### Shape and the one invariant

`.bstage` (exists) and `.bgrid` (new, absolutely positioned sibling inside
`.browse`, own vertical snap scroller, **pages of four**). While the grid is up
the deck is `visibility:hidden` (`.bstage.is-behind`) so every `offset/height`
read keeps working.

`visibility:hidden` does not stop media, so the invariant is code, not CSS:

```js
// The grid owns the glass. While it is open the deck neither plays, downloads,
// settles nor marks: these three return before their side effects.
function activate() { if (S.closed) return; … if (G.open) return; … }
function onSettle(e) { if (S.closed || G.open) return; … }
function onScroll(e) { if (S.closed || G.open) return; … }
```

### State

```js
const SLOTS = 4;
const G = { open: false, root: null, pages: [], p: 0, slots: [] };
// slots: the pk lists of the painted pages, G.slots[p] = "pk1 pk2 …", used to
// skip a repaint that would throw away a live tile (see "Scroll discipline").
```

The projection is a function, never a stored array, so it cannot go stale when
`S.items` grows, `mergeStories()` appends or `dropStory()` splices:

```js
const postList = () => S.items.filter(it => it.kind !== "story");   // R11
```

### Page model

1. **`pageCount = max(1, ceil((posts + 1) / 4))`** — the `+1` is the tail, so
   `Παλαιότερα…` exists at exactly four, exactly eight, and every size in between.
2. **Every page is a shell from the first frame** (`height:100%`, empty). Offsets
   are real before any picture loads, so entering page 7 is not clamped to 0.
   Only content is lazy: `p-1`, `p`, `p+1`.
3. **Entry never yields −1:** the glass card if it is a post, else the nearest
   post above it, else the first post, else page 0 with only the tail slot.
4. **The tail fills the rest of its page** (round-2 blocking 5: a tail in a
   quarter cell next to an empty cell is the "hole" R12 forbids, and it is the
   *default* size — `PAGE = 10` gives 11 cells):

```css
/* The tail is one cell, auto-placed after the last post — never a span. A span
   of `1 / -1` looks right at n=1,2,9,10 and pushes the tail into an implicit
   third row at n=3 and n=11, leaving a hole and shrinking the three posts
   (measured in Chromium at 390x844). Cells after it on a partial page stay
   black, which is what a grid's last row is. */
.bslot.is-tail { }              /* placement is the grid's; only the page varies */
.bpage.is-tail { grid-template-columns: 100%; grid-template-rows: 100%; }
.bslot.is-tail .bend { height: 100%; }
```

`paintPage` adds `is-tail` to the page only when it holds no posts, and
`is-tail` to the slot whenever the tail shares the page. `tests/grid_probe.py`
measures every awkward size in Chromium at 390×844 and 320×568: no slot may sit
in a third row, and the tail must sit inside its own page.

### Scroll discipline (round-2 blocking 1 / real 3)

`scroll` and `scrollend` are registered with `capture: true` (that is how a
descendant scroller reaches the listener — the deck's own comment at
`browse.js:1320`). Therefore **every** handler filters on the target, and every
repaint is a no-op when the content did not change:

```js
function onGridScroll(e) {
  if (e.target !== G.root) return;      // a tile's album is not a page event
  clearTimeout(G.quiet); G.quiet = setTimeout(gridSettle, SETTLE_MS);
}

function gridSettle(e) {
  if (e && e.target !== G.root) return;
  clearTimeout(G.quiet);
  const p = pageIndex();
  const was = G.p;
  G.p = p;
  paintAround(p);
  if (was !== p) G.root.dispatchEvent(new CustomEvent("bgrid:page"));
}

// Repainting is not free: it recreates the tiles and resets every album to
// picture 1. Skip it when the page would render identically.
function paintPage(p) {
  const node = G.pages[p];
  if (!node) return;
  const posts = postList();
  const four = posts.slice(p * SLOTS, p * SLOTS + SLOTS);
  const tail = p === pageCount() - 1 && four.length < SLOTS;
  const key = four.map(it => it.pk).join(" ") + (tail ? " +tail" : "");
  if (node.dataset.pks === key) return;
  node.dataset.pks = key;
  node.classList.toggle("is-tail", four.length === 0);
  node.innerHTML = four.map(slotHTML).join("") + (tail ? tailSlotHTML() : "");
}
```

With that pair, a horizontal tile swipe never arms a page settle (target filter)
and a page settle never rebuilds the page it just arrived on (pk cache). The
album position survives.

### The tile

```js
function slotHTML(it) {
  const who = it.account?.username || it.account?.pk || "";
  const face = it.account?.pic
    ? `<img class="bavatar" src="${esc(it.account.pic)}" alt="">` : "";
  const pics_ = pics(it);
  const cells = pics_.length ? pics_.map((p, k) => {
    // A tile is a still. A film shows its poster; a film with no poster shows
    // the sentence, because its `thumb` URL is the video itself (main.py's
    // `?size=t` falls back to `src_url`) and an <img> would fetch video bytes.
    const still = p.type === "video" ? (p.poster ? p.thumb : "") : (p.thumb || p.full);
    return still
      ? `<div class="bslot-pic"><img class="bmedia" src="${esc(still)}"
           alt="${esc(who)} — ${esc(picKind(it, k))}" loading="lazy"
           draggable="false"></div>`
      : `<div class="bslot-pic"><p class="bfail">${esc(STR.imgFailed)}</p></div>`;
  }).join("") : `<div class="bslot-pic"><p class="bfail">${esc(STR.imgFailed)}</p></div>`;
  return `<div class="bslot" role="button" tabindex="0" data-pk="${esc(it.pk)}"
      aria-label="${esc(who)} — ${esc(STR.gridTile(pics_.length, pics(it, 0))) }"
      ><div class="bslot-pics">${cells}</div>
      <p class="bslot-who">${face}<span>${esc(who)}</span></p></div>`;
}
```

- **`poster` is a new field on a resource** (round-2 blocking 6). `_res`
  (`app/main.py:352-356`) gains `"poster": bool(r.get("poster_url"))`. Additive;
  nothing reads it but the grid. This is the one server change, and it exists
  because the client cannot otherwise tell a poster from a video URL.
- Accessibility: the tail slot carries **no** role or tabindex (it contains a
  real `<button>`); tile labels are username + kind + position, so four posts by
  one account are distinguishable.
- `object-fit: contain` in a tile, and in the 1× card. **Amended after the owner
  used it:** cover was the earlier choice (a full-bleed cell), but a quarter is
  rarely the picture's shape, so it cropped what the author framed. The tile
  letterboxes instead; the black is the page's own background and costs nothing.

### Failed pictures

One delegated capture listener per page, installed at shell creation, replacing
the failed cell with the deck's own sentence — the deck's `onMediaError`
(`browse.js:505`) in one line:

```js
function buildShells() {
  G.pages = [];
  for (let p = 0; p < pageCount(); p++) {
    const node = document.createElement("div");
    node.className = "bpage";
    node.addEventListener("error", e => {
      const pic = e.target.closest?.(".bslot-pic");
      if (pic) pic.innerHTML = `<p class="bfail">${esc(STR.imgFailed)}</p>`;
    }, true);
    G.root.append(node);
    G.pages.push(node);
  }
}
```

### Pause and resume (round-2 blocking 2)

`setPlaying(null)` ends with `old.currentTime = 0` (`browse.js:453`), so it can
not be the grid's pause button. The grid pauses in place and leaves `playing`
pointing at the film:

```js
// openGrid
const v = currentVideo(S.nodes[S.i]);
if (v) {
  S.keepTime = { pk: S.items[S.i]?.pk, t: v.currentTime, was: !v.paused };
  v.pause();
  // no setPlaying(null): that is where currentTime = 0 lives
}

// setPlaying(v, …), where the element is assigned its src:
const keep = S.keepTime;
if (keep && v && v.closest?.(".bslide")?.dataset.pk === keep.pk) {
  v.currentTime = keep.t;
  S.keepTime = null;
  if (keep.was) v.play().catch(() => {});
}
```

Unconditional capture (paused or not), cleared only on consumption — a stale pk
cannot resume a different film.

### Open, close, and the deck's own state

```js
function openGrid() {
  if (G.open) return;
  const v = currentVideo(S.nodes[S.i]);
  if (v) { S.keepTime = { pk: S.items[S.i]?.pk, t: v.currentTime, was: !v.paused }; v.pause(); }
  clearTimeout(S.storyTimer);
  G.p = entryPage();
  G.root = document.createElement("div");
  G.root.className = "bgrid";
  G.root.tabIndex = -1;
  G.root.setAttribute("role", "group");
  G.root.setAttribute("aria-label", STR.grid);
  root.insertBefore(G.root, stage.nextSibling);
  stage.classList.add("is-behind");
  G.open = true;
  buildShells();
  paintAround(G.p);
  G.root.scrollTop = G.p * G.root.clientHeight;
  zoomLabel();
  G.root.addEventListener("scroll", onGridScroll, true);
  G.root.addEventListener("scrollend", gridSettle, true);
  G.root.focus();
}

function closeGrid(pk = null) {
  if (!G.open) return false;
  const back = pk ? S.items.find(it => it.pk === pk) : S.items[G.top?.[0] ?? S.i];
  G.open = false;
  G.root.removeEventListener("scroll", onGridScroll, true);
  G.root.removeEventListener("scrollend", gridSettle, true);
  G.root.remove();
  G.root = null; G.pages = []; G.slots = [];
  stage.classList.remove("is-behind");
  zoomLabel();
  const i = back ? S.items.indexOf(back) : S.i;   // -1 clamps to 0 in goTo
  S.i = Math.max(0, i);            // activate() reads S.i, not scrollTop
  goTo(S.i, true);
  if (!S.closed) activate();
  root.querySelector("[data-act=zoom]")?.focus();
  return true;
}
```

Two things that look redundant and are not:

- `S.i = i` **before** `activate()`: `goTo` only writes the offset, and `S.i` is
  written by the settle that has not run yet. Without this, `activate()` marks
  the *previous* card seen — permanently (round-2 blocking 3).
- `activate()` is called explicitly: returning to the offset already on the glass
  fires no `scroll`, so nothing would settle and the card would stay dead.

`closeGrid(pk)` takes the **pk**, and does one `find` — the only index space in
play is `S.items`, and story cards cannot shift it (round-2 nit: the earlier
`postList()[to]` indexing).

### Keys (round-2 blocking 4)

`onKey` is a capture listener on `document`, and today's `Escape` branch sits
above the `inControl` computation. The order is therefore defined once, at the
top of `onKey`:

```js
function onKey(e) {
  if (S.closed || e.repeat) return;
  const inControl = !!e.target?.closest?.(
    "[data-act], [role=button], input, textarea, select, a, button");
  if (e.key === "Escape") {
    const sheet = root.querySelector(".bsheet");
    if (sheet && sheet.getAttribute("open") !== null) return;   // the sheet owns it
    e.preventDefault();
    return G.open ? closeGrid() : leave();                       // close, not exit
  }
  if (G.open) {
    if (inControl && (e.key === " " || e.key === "Enter")) return;  // the tail's own button
    return gridKey(e);
  }
  if (inControl) return;
  …existing Space / arrows / Home / End / PageUp / PageDown…
}
```

`gridKey`: `ArrowDown`/`PageDown` → `goPage(G.p + 1)`; `ArrowUp`/`PageUp` →
`goPage(G.p - 1)`; `Home`/`End` → first/last; everything else → `preventDefault`
and nothing (no film on the glass; arrows must not touch albums — R13).

`goPage` uses the deck's own rule (round-2 real 5): instant beyond two pages,
because sixteen pages of fly-by is disorienting and `scroll-snap-stop: always`
can stop it mid-flight.

```js
function goPage(p) {
  const k = Math.max(0, Math.min(pageCount() - 1, p));
  G.root.scrollTo({ top: k * G.root.clientHeight,
    behavior: reducedMotion() || Math.abs(k - G.p) > 2 ? "instant" : "smooth" });
}

function pageIndex() {          // clamped both ends: iOS rubber-band is negative
  return Math.max(0, Math.min(pageCount() - 1,
    Math.round(G.root.scrollTop / (G.root.clientHeight || 1))));
}
```

### Chrome and the five strings

```html
<button type="button" class="bzoom" data-act="zoom"
        aria-label="${esc(STR.gridOpen)}" title="${esc(STR.gridOpen)}">1×</button>
```

It is the fourth child of `.bchrome` (after `newest`, `fresh`, `exit` — tab order
follows the DOM, and the toggle is the one control that is always present). The
three Greek labels are wide — `min-width:44px; padding:0 8px` keeps the row on a
320 px glass.

```js
function zoomLabel() {
  const b = root.querySelector("[data-act=zoom]");
  if (!b) return;
  const open = G.open;
  b.textContent = open ? "2×" : "1×";          // the current mode
  const act = open ? STR.gridClose : STR.gridOpen;
  b.setAttribute("aria-label", act);
  b.setAttribute("title", act);
}
```

Called from `openGrid`, `closeGrid`, and once at mount (so the deck shows `1×`
before anything is pressed). Five new keys, all referenced: `grid`, `gridOpen`,
`gridClose`, `gridTile(n, kind)` — `test_copy.py:104` fails on an unused key, so
the count must match exactly.

`newest`, `fresh`, `exit` while the grid is open: **`closeGrid()` first, then the
action.** Without it `newest` scrolls the invisible deck, `fresh` remounts under
an open grid, and `exit` tears down with a grid attached.

### Teardown (round-2 real 4)

`cleanup()` sets `S.closed = true` **before** `closeGrid()`, and `closeGrid`'s
`activate()` is guarded by `if (!S.closed)`. Otherwise exiting from the grid
starts a film on a page that is removed four lines later.

## Alternatives

Rejected, with the reason, so a later session does not re-propose them.

1. **`transform: scale(.5)` on the deck** — the literal "zoom out". One card at
   half size; the other three positions do not exist.
2. **Make `.bstage` render pages of four** — `indexAt`, `appendItems`'
   insert-before-tail, `rerender`, `dropStory`, `loadOlder`'s `goTo(before)` and
   the 504-assertion geometry pass all assume one item per snap point.
3. **Four `<video>`s with a mute arbiter** — rejected by the owner; iOS caps
   decoders and autoplay policy is per element.
4. **A `#/grid` route** — rejected in Q3/Q5; adds history semantics R4 does not have.
5. **JS-driven paging** — the file's opening paragraph: hand-rolled scrolling is
   how a card ends up half off the screen.
6. **Pointer bookkeeping for tap-vs-drag** — the browser already suppresses
   `click` after a scroll; a hand-rolled version misses cancel and non-primary.
7. **The bulletin's `.inbox` rows as the overview** — text rows; and it is
   already the view you leave to reach the deck.
8. **Remembering the mode** — rejected by R4.

## Detailed Implementation

### Files

| File | Change |
|---|---|
| `app/main.py` | one line: `"poster": bool(r.get("poster_url"))` on each resource in the feed payload. |
| `app/static/browse.js` | grid module (~200 lines): `G`, `postList`, `entryPost`/`entryPage`, `buildShells`, `paintPage`, `paintAround`, `pageIndex`, `goPage`, `settlePage` (page-only in part A), `gridSettle`, `onGridScroll`, `gridKey`, `openGrid`, `closeGrid`, `refreshGrid`, `slotHTML`, `tailSlotHTML`, `zoomLabel`, `bindTail(node, paint)`, `S.keepTime` in `setPlaying`, `!G.open` gates, `S.i` write in `closeGrid`, key order, `cleanup`. |
| `app/static/style.css` | `.bgrid`, `.bpage`, `.bslot`, `.bslot.is-tail`, `.bpage.is-tail`, `.bslot-pics`, `.bslot-pic`, `.bslot-who` (+`span{min-width:0}`), `.bzoom`, `.bstage.is-behind`. |
| `app/static/str.js` | `grid`, `gridOpen`, `gridClose`, `gridTile(n, kind)`. |
| `tests/fake_dom.mjs` | extracted from `browse_check.mjs`, plus the model below. |
| `tests/browse_check.mjs` | imports the fake DOM; assertions untouched. |
| `tests/feed_grid_check.mjs` | new harness. |
| `docs/phase-status.md` | one row per phase. |

### Missing helper bodies the reviewer could not find (round-2 real 2)

```js
function entryPost() {
  const at = S.items[S.i];
  if (at && at.kind !== "story") return at;
  for (let k = Math.min(S.i, S.items.length) - 1; k >= 0; k--)
    if (S.items[k].kind !== "story") return S.items[k];
  return postList()[0] || null;
}
const entryPage = () => {
  const i = postList().indexOf(entryPost());
  return i < 0 ? 0 : Math.floor(i / SLOTS);
};

function paintAround(p) {
  for (const k of [p - 1, p, p + 1])
    if (k >= 0 && k < G.pages.length) paintPage(k);   // up as well as down
}

function tailSlotHTML() {
  return `<div class="bslot is-tail"><div class="bend">${tailHTML()}</div></div>`;
}

// One owner per tail: the deck repaints its own slide, the grid the page.
// Used by loadOlder's "nothing grew" branch, its catch, and retry.
function repaintTails() {
  paintTail();
  if (G.open) paintPage(G.p);
}
```

`bindTail(node, paint)` keeps the existing `older`/`retry` selectors
(`[data-act=older]`, `[data-act=retry]`) and calls `repaintTails` as `paint` —
no new `data-act` names, so the harness and the CSS already know them.

### The fake DOM must model heights (round-2 real 10)

Without this the harness proves arithmetic, not geometry. `tests/fake_dom.mjs`:

- `clientHeight` is no longer a constant: an element's height is its own
  `height` style when it is `100%`/px, else the parent's (percentage resolution
  against a known parent), with a `clientHeight` override for the harness root
  (800 for the deck's glass, 800 for `.bgrid`, exactly as a phone).
- `scrollHeight` = sum of children's heights; `scrollTo` **clamps** to
  `[0, scrollHeight - clientHeight]` (today it never clamps, which is why the
  wrong page model would pass).
- `settle()` dispatches `scrollend` on an element the way the browser does —
  after a scroll, not instantly.
- `console`-visible `ok()`/`fail` counting unchanged.

### Edge cases

1. **Entering mid-page** — page containing the card; R2 amended below.
2. **Tail, story card, or empty deck on the glass** — `entryPost` walks back; page 0
   with a lone tail slot if there is no post at all.
3. **n = 1, 2, 3, 9, 10, 11, 64** — the harness covers these; the tail spans the
   remainder of its page, or gets the page alone.
4. **A page grows under the thumb** (older batch, unseen page) — `refreshGrid()`
   recomputes the shell list, repaints only pages whose pk key changed, and
   re-anchors `scrollTop = G.p * clientHeight`.
5. **A 404 thumbnail** — delegated `error` listener → `bfail` sentence.
6. **Reduced motion** — pages jump; nothing starts by itself.
7. **iOS rubber-band** — `pageIndex()` clamps at 0.
8. **`/api/newest`'s `unshift` while the grid is open** — skipped
   (`fetchUnseen`), because a pk with no matching `S.nodes` entry desynchronises
   the deck. Cost: a mid-grid arrival appears on the next mount.
9. **`loadOlder` while the grid is open** — no `goTo` on the hidden deck, and
   `refreshGrid()` after.

### Phases (formalised in `docs/phase-status.md`)

| Phase | Done when | Check |
|---|---|---|
| **P1 harness foundation** | the fake DOM is its own module, models heights, clamps `scrollTo`, and `browse_check.mjs` still passes with its assertions untouched | `node tests/browse_check.mjs` |
| **P2 pages** | `1×`→`2×` opens on the page containing the glass card (page 7 tested); `2×` returns to that page's top-left; zero `<video>` in the grid; tail spans the remainder at n=1,2,3,9,10,11; chrome row fits 320 px | `feed_grid_check.mjs` + `browse_check.mjs` green |
| **P3 tiles** | four posters, `thumb`/poster rule, `bfail` on 404, per-tile album stays where it was after a page settle, click opens 1× at that pk | harness + `curl /api/feed` shows `poster` |
| **P4 plumbing** | `activate`/`prefetch` silent under the grid; keys per the order above (tail button operable, Escape closes); `closeGrid` marks only the returned card; `cleanup` while open starts nothing; film resumes at its own time | harness + `pytest -q` (264) |

Part B adds P5 (dwell) and P6 (live at 390×844 and 320×568). The authority for
phase numbering, "done when" and evidence is `docs/phase-status.md`.

## Amendments to the requirements (visible, not silent)

| Req | Was | Now | Why |
|---|---|---|---|
| R1 | "the system shall offer a 1×/2× toggle … labelled `1×` while a single card is on the glass" | "…the toggle shall be present whenever the deck is mounted, labelled with the current mode (`1×` / `2×`), and its accessible name shall be the action." | the fourth button is always there; a control that appears only on some cards is a control you cannot find |
| R2 | "the four items **starting at** the card that was on the glass" | "the page **containing** the card that was on the glass" | a page is four aligned cells; "starting at" cannot be honoured mid-page without padding the page with earlier posts |
| R6 | "a press that moves less than the deck's existing tap slop" | "a press the browser delivers as a `click`" | no pointer layer or slop constant exists; the browser already suppresses `click` after a drag |
| R7 | "a horizontal drag of at least the deck's existing swipe threshold" | "a drag that scrolls the tile's own album strip" | both axes are native scrolling; no threshold exists to reuse |
| R8 | "a vertical drag of at least the deck's existing swipe threshold" | "a vertical drag that scrolls the grid" | as R7 |
| R12 | "when fewer than four **unseen** items remain … in the first free tile" | "the tail takes the first free tile and spans the rest of its page, or a page of its own when the last page is full; the projection is every post in the deck" | at exactly four posts there was no free tile; and the projection includes the archive the deck appended |
| R9, R10 | — | moved to `docs/designs/feed-grid-seen.md` | they are semantics, not geometry; part A marks nothing seen |

## Round-2 closure (so the next reader can check, not trust)

| Finding | Closed by |
|---|---|
| nested-scroll settle rebuilt tiles (B1) | `e.target !== G.root` filter + `dataset.pks` no-op |
| `keepTime` could not survive `setPlaying(null)` (B2) | pause in place, `{pk, t, was}`, restore in `setPlaying` |
| `activate()` marked the stale `S.i` (B3) | `S.i = i` before `activate()` |
| key gate order broke Escape and R13 (B4) | one ordered `onKey` head, Escape before the grid gate |
| tail in a quarter cell, empty hole at n=10 (B5) | `is-tail` spans the remaining cells; harness sizes 1–11 |
| `thumb` is the original / the video file (B6) | `poster` field + `<img>` only for a real still |
| tail never learns it is done (R1) | `repaintTails()` from both `loadOlder` branches and `retry` |
| five helpers called but undefined (R2) | bodies above; no per-settle rebinding (delegated `error`) |
| every settle rebuilt twelve tiles (R3) | pk-key cache; "handful of pages" claim dropped |
| `cleanup()` before `S.closed` (R4) | `S.closed = true` first, `activate` guarded |
| smooth scroll to `End` (R5) | instant beyond two pages |
| amendments said "four", listed five, R2 missing (R6) | table above, seven rows, R2 included |
| nested interactive in the tail tile (R7) | tail slot has no role; tile labels carry kind + position |
| no error path for a 404 tile (R8) | delegated capture listener |
| five strings, one used (R9) | markup + `zoomLabel` shown, four keys used |
| fake DOM could not express geometry (R10) | height model specified |
| `pageIndex` could be −1 (R11) | clamped both ends |
