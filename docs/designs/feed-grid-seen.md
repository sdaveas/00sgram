# Feed grid — design, part B: the dwell that marks four seen

Depends on `docs/designs/feed-grid.md` (part A: the view). Owns requirements **R9
and R10** from `docs/requirements/feed-grid.md`. Changes nothing in part A.

Split out because it is a *semantics* change (four posts become seen at once, and
the unread run is the product), not a geometry problem — and because a document
carrying both kept failing review on detail that belongs to one or the other.

## Problem

In the deck, one card is on the glass and `activate()` marks it seen
immediately (`browse.js:1069-1072`). In a 2×2, four posts are "on the glass" at
once, and the unread run is what the product is made of: "seen" is the only
irreversible thing a viewer does by accident. Marking on arrival would let one
press of «2×» burn four posts the reader only glimpsed. Not marking at all means
zooming out and back leaves the run untouched, and the overview becomes a thing
that never remembers anything.

The owner's answer (Q4): **the page must stay put for a moment, then all four
count.**

## Technical Plan

### The timer, and its single writer

`VIEW_MS` is **1000 ms** — the constant the story card already uses for
"watched" (`browse.js:26`). R9 said "~1.5 s" and was amended.

`G.top` (the four posts of the settled page) is written by one function only:

```js
function settlePage() {
  if (!G.open) return;
  clearTimeout(G.timer);
  const p = pageIndex();
  const posts = postList();
  G.p = p;
  G.top = posts.slice(p * SLOTS, p * SLOTS + SLOTS);
  G.timer = setTimeout(() => {
    G.timer = null;
    if (!G.open || G.p !== pageIndex()) return;          // R10
    for (const it of G.top) {
      if (it.seen) continue;
      it.seen = true;
      H.markSeenLocally(it.pk);
    }
    if (G.top[0]) rememberPk(G.top[0].pk);
  }, VIEW_MS);
}
```

`gridSettle` calls it after repainting; `openGrid` calls it once. Nothing else
touches `G.timer` or `G.top`.

### Cancellation is the whole requirement

Three ways a page can "not have been looked at", and each cancels:

1. **Any grid movement** — `onGridScroll` clears the timer on the first scroll
   event, so a drag that goes halfway and comes back never marks (the deck's
   story dwell behaves the same way, `browse.js:1104-1108`).
2. **A repaint that changes the page** — `refreshGrid()` (older batch, unseen
   page) clears `G.timer` before repainting and re-arms via `settlePage()`, so a
   mark can never land on posts that left the glass (round-2 real 13).
3. **Leaving** — `closeGrid()` clears the timer. A reader who presses `1×` after
   300 ms marks nothing; the returned card is then marked by the deck's own
   `activate()`, which is the correct one post.

### One request, no new endpoint

`H.markSeenLocally` (`app.js:57`) is idempotent against `seenLocal`, queues,
debounces ~2 s, and `flushSeen` (`app.js:45`) posts one `{pks}` array, re-queueing
on failure. Four calls therefore produce **one** `POST /api/posts/seen` (R9's
"one call" holds), and a failure retries by itself. `store.mark_seen` already
takes a sequence (`store.py:415`, first-write-wins).

### The counter caveat — measured, not asserted

Round-1 and round-2 both flagged my earlier claim. The truth, read from
`store.py`: `remaining = item_count − consumed`, where `consumed` is a **live
predicate** over membership (`_membership`, `store.py:535`), not a frozen list.
An `/api/older` post can satisfy that predicate, so marking one seen *may* lower
`remaining` — my "it does not move" statement was wrong.

Therefore the acceptance check is a measurement, not an assertion:

> Take a fresh session with N unseen. Open 2×, dwell on one page, note the
> counter, then `curl /api/status`. Record what it is. Do not claim a number in
> advance.

## Alternatives

1. **Mark on arrival** (a page settle marks four immediately). Rejected by the
   owner (Q4) and it makes the overview destructive: a glance is a commitment.
2. **Mark only the tapped tile.** Rejected in Q4; it also makes the grid
   pointless as a survey — you would have to open each post to clear it.
3. **A per-tile dwell** (each cell times itself; swipe across the page marks some).
   Four timers to cancel, and "which of these did I look at" is not a question the
   glass can answer.
4. **Mark everything the page ever showed** (lazy mark on page change). Marks
   posts that flashed past at fling speed — exactly the failure the story dwell
   was introduced to stop.
5. **Reuse `activate()`'s immediate mark and add nothing.** That is the deck's
   rule applied to four cards; it makes `2×` the fastest way to empty the unread
   run.

## Detailed Implementation

### Files

| File | Change |
|---|---|
| `app/static/browse.js` | `G.timer`, `G.top`, `settlePage()`, the two lines in `onGridScroll`/`refreshGrid`, `closeGrid`'s clear. ~35 lines, all in part A's module. |
| `tests/feed_grid_check.mjs` | clock-stubbed checks (below). |

### Checks (P5)

- A settled page marks exactly the four pks of that page, once, after `VIEW_MS`.
- A page flip at 300 ms marks **nothing**.
- A drag that scrolls and returns marks nothing.
- `closeGrid` before `VIEW_MS` marks nothing in the grid.
- `refreshGrid` after an older batch does not mark a post that is no longer on
  the page.
- `rememberPk` is never `"undefined"` (tail-only page has no posts).
- Seen already-marker posts are skipped (`it.seen` guard) — no duplicate queue
  entries.

Clock: the harness drives a fake `setTimeout` registry (`tick(ms)`), which the
existing `browse_check.mjs` already does for its settle fallback.

### Phase

| Phase | Done when | Evidence |
|---|---|---|
| **P5 dwell** | all seven checks above pass; the deck's own seen path unchanged (`browse_check.mjs` green) | `node tests/feed_grid_check.mjs` |
| **P6 live** | on the Mac dev server at 390×844: four tiles for ~1 s → back to 1× → the counter and the bulletin show four seen; a fast flip marks none | `tests/live_grid_seen.py`, screenshot in `docs/shots/` |
