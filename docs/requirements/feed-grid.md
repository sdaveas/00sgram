# Feed grid (1× → 2×)

Interview: 2026-11-27, owner answers Q1–Q6.

## Problem — who hurts, and what breaks today

The deck (`app/static/browse.js`) is one card per screen: the stage is a
scroll-snap column with `scroll-snap-stop: always`, so a fling cannot skip a
card. That is right for watching, wrong for surveying. To see what the unread
run holds, the owner must swipe through it one card at a time, and every card
swiped past is a card whose album, caption and film had to be laid out first.
There is no overview: no way to see four posts at once, decide what is worth
opening, and dive into that one.

The old windowed feed (`.inbox`-shaped rows, `/api/feed` + `/api/older`) is not
this: it is text rows with a thumbnail, not four cards.

## Requirements

Each is EARS: **When** \<trigger\>, the system **shall** \<response\>.

1. When the deck is showing a full card, the system shall offer a 1×/2× toggle
   as the fourth button in the existing top-right chrome set (`.bchrome`, beside
   `newest`, `fresh`, `exit`), labelled `1×` while a single card is on the glass
   and `2×` while the grid is.
2. When the 1×/2× toggle is pressed in 1× mode, the system shall replace the
   single card, without a page reload and without losing the stream position,
   with a 2×2 grid of the four items starting at the card that was on the glass.
3. When the 1×/2× toggle is pressed in 2× mode, the system shall return to the
   single card for the grid's **top-left item**, with the deck's normal state
   (stream position, seen marks, album index of that card) intact.
4. When the deck is entered or the page is reloaded, the system shall start in
   1× mode: the grid is not remembered on the device, and no preference key is
   written for it.
5. When the grid is on the glass, the system shall not play any video and shall
   not load any video file: each video tile shows its poster (`pic.thumb`), and
   nothing in the grid calls `play()`.
6. When a tile is pressed and the browser delivers that press as a `click` (no
   scroll happened), the system shall open that item as a full 1× card — the only
   place a film plays, and therefore the only place sound can happen at all.
7. When a horizontal drag scrolls a tile's own album strip, the system shall
   advance that tile's album and shall leave the other three tiles exactly as
   they were.
8. When a vertical drag scrolls the grid, the system shall move all four tiles
   together to the next/previous four items, as one page — independent of which
   tile the drag started on.
9. When a grid page has fully settled (all four tiles painted) and has stayed on
   the glass for `VIEW_MS` (1000 ms, the constant the deck already uses for a
   story's "watched"), the system shall mark all four items seen in one
   `POST /api/posts/seen` call and shall update `seenLocal` immediately.
10. When the page moves before the dwell elapses, the system shall not mark any
    item of the abandoned page seen.
11. When an item is a story card, the system shall keep it a full-card item: the
    grid shows posts only, and a grid page skips story cards rather than watching
    a ring by showing it.
12. When the grid is showing its last page, the system shall put the deck's
    existing end-of-the-stream card (the one with the `Παλαιότερα…` control) in
    the first free tile, and on a page of its own when the last page of posts is
    full, so the way further back always exists. A partial page's remaining
    cells stay empty (black). The grid's projection is every post in the deck
    (unseen run plus the archive the deck appended), not unseen posts only.
13. When the grid is on the glass and the device has a keyboard, `ArrowDown` /
    `PageDown` shall move one page forward and `ArrowUp` / `PageUp` one page back;
    the arrow keys shall not change any tile's album.
14. When the grid is on the glass, the system shall keep the existing exit
    control, the session semantics (`/api/feed`, `/api/newest`, `/api/older`,
    one open session per device) and the deck's own counters unchanged: the
    counter reads the same post ordinal whether the card is shown alone or as a
    tile.
15. When the grid pages past the last unseen page, the system shall reuse the
    deck's existing older-batch path — ten more posts per press — and shall not
    fetch anything the deck would not fetch.
16. When a card's album has only one picture, a horizontal drag on that tile
    shall do nothing and shall not move the page.

## Out of scope

Written down so a later session does not add them by accident.

- **Pinch to zoom.** The owner chose the 1×/2× button instead (Q3 → Q5). No
  gesture-based zoom level.
- **Remembering the mode.** Not persisted, per R4. The device key that stores
  windowed/browse mode stays untouched.
- **A wall of independently scrolling columns.** Q1 settled on one page of four;
  per-tile vertical scrolling is a different product.
- **Zoom levels beyond 2×.** No 3×N, no density slider, no zoom by pinch scale.
- **Video playback inside a tile.** Grid tiles are posters (R5); sound exists
  only in the 1× card, so "at most one card with sound" is structural, not a
  mute-enforcer that has to arbitrate between four elements.
- **Story cards in the grid**, per R11.
- **A grid for the chat/inbox views.** The deck only.
- **The Pi deployment.** This feature is verified on the Mac dev server and the
  live WebKit harness; shipping it to the Pi is a separate deploy step.
- **Telegram relay of anything.** The relay reads the feed API; grid state is
  client-only and invisible to it.

## Open unknowns

1. **Does `.bstage`'s scroll-snap survive a 2×2 page, or does the grid need its
   own paging?** A snap point per card is one axis; a page of four is two. Cheapest
   experiment: a throwaway harness page inside the real container at 390×844 and
   320×568 in WebKit, four tiles per page, one fling — measure settled offsets and
   whether a fling can land between pages. Settles R8's implementation, not its
   wording.
2. **Does a diagonal drag resolve to one axis?** The deck already locks an axis
   per gesture; with a tile inside, a drag can mean "this tile's album" *and* "the
   page". Cheapest experiment: extend `tests/browse_check.mjs` with a synthetic
   diagonal drag on a tile and assert one, not both, moved.
3. **Does `POST /api/posts/seen` with four pks keep the session counter honest?**
   `mark_seen` already takes a sequence. Cheapest experiment: on a scratch session,
   post four pks and compare `/api/status` before and after — the unread count must
   drop by exactly four, once.
4. **Does the grid cost a video fetch anywhere?** `preload="none"` plus `poster`
   should mean zero. Cheapest experiment: grep for `play()` in the grid path plus a
   harness assertion that `currentSrc` on every tile `<video>` is empty.

## Acceptance criteria (owner-facing, checkable by hand)

- Deck shows `1×` in the chrome; pressing it gives four posters, no sound.
- Pressing `2×` returns to one card, and the card is the grid's top-left post.
- A horizontal drag on the bottom-right tile changes only that tile's picture.
- A vertical drag moves all four, never one.
- Four tiles on screen for `VIEW_MS` (~1 s), then back to 1×: the counter has
  advanced by four — for posts of the unseen run; a post that came in through
  the older batch is outside the session snapshot and does not move the counter.
  The bulletin shows those four as seen.
- Tap a tile: the film plays, sound works; the other three are not on the glass.
- Reload: back to one card (nothing remembered).
