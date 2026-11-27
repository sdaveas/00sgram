// Runs the shipped grid against a fake DOM, the same way `browse_check.mjs`
// runs the deck. The questions are the same ones — which card is where, and
// what is on the glass — so it mounts the real `browse.js` and reads offsets.
//
// Nothing here touches the network or Instagram: `H.api` is a stub that records
// the calls it was given.
import * as browseView from "../app/static/browse.js";
import { STR } from "../app/static/str.js";
import { makeDom } from "./fake_dom.mjs";

let fail = 0;
const ok = (cond, msg) => {
  console.log(`${cond ? "ok  " : "FAIL"} ${msg}`);
  if (!cond) fail++;
};

// ------------------------------------------------------------------ fake DOM
const dom = makeDom();
const { El, doc } = dom;

// ---------------------------------------------------------------- fixture
const calls = [];
const seen = [];          // what activate() marked, in order
const exits = { n: 0 };
let api = {};
const state = {
  session: { id: "s1", remaining: 12 },
  settings: {},
  feed: { seenLocal: new Set(), remaining: 12 },
};

browseView.init({
  state,
  esc: s => String(s ?? "").replace(/[&<>"']/g,
    c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c])),
  when: () => "",
  navigate: () => {},
  exit: () => { exits.n += 1; },
  markSeenLocally: pk => { seen.push(pk); state.feed.seenLocal.add(pk); },
  loadBase: async () => {},
  mutedPref: () => true,
  rememberMute: () => {},
  beginSession: async () => {},
  reenter: () => {},
  api: async (path, opts = {}) => {
    calls.push(`${opts.method || "GET"} ${path}`);
    const hit = Object.keys(api).sort((a, b) => b.length - a.length)
      .find(k => path.startsWith(k));
    return hit ? api[hit](path, opts) : { items: [], next_cursor: null };
  },
});

// A film post: the grid must show its still, never a player, so the fixture
// makes every post a film — with the poster a real feed gives it. That is the
// case where a missing rule would show.
const post = (i, over = {}) => ({
  pk: `p${i}`, account: { pk: "a1", username: `maria${i}`, pic: "" },
  kind: "photo", taken_at: 1_700_000_000 - i, caption: "", seen: false,
  liked: false,
  resources: [{ idx: 0, type: "video", thumb: `/t${i}`, full: `/v${i}`, poster: true }],
  ...over,
});

const feed = n => ({
  items: Array.from({ length: n }, (_, i) => post(i)),
  next_cursor: null, tail_cursor: "1_1",
});
const feedOf = items => ({ items, next_cursor: null, tail_cursor: "1_1" });

// `list` is a fixture with its own mix of resources; `n` is the plain one.
const mount = async (n, extra = {}, list = null) => {
  // Each mount is a fresh page load: nothing is seen yet.
  state.feed.seenLocal = new Set();
  api = { "/api/feed": () => list || feed(n), ...extra };
  const app = new El("app");
  const stop = await browseView.browse(app);
  // The story tray answers after the first paint, by design.
  await new Promise(r => setTimeout(r, 0));
  const root = app.children[0];
  const stage = root.querySelector(".bstage");
  return {
    app, root, stage, stop,
    grid: () => root.querySelector(".bgrid"),
    zoom: () => root.querySelector('[data-act="zoom"]'),
    // What the browser does when a thumb stops: the offset, then the settle.
    settleDeck: async i => {
      stage.scrollTop = i * stage.clientHeight;
      dom.settle(stage);
      await new Promise(r => setTimeout(r, 0));
    },
  };
};

// ------------------------------------------------------------------ the mode
const d = await mount(12);
ok(d.zoom()?.textContent === "1×", "the mount shows the mode it is in: one card, 1×");
ok(d.zoom()?.getAttribute("aria-label") === STR.gridOpen,
  "and its name is the action («Τέσσερα τη φορά»), not the mode");

// --------------------------------------------------------- open on the page
// Card 11 is the last of twelve: the page it belongs to is page 2 (items 8–11),
// not page 0. A grid that always opened at the top would lose the reader's place.
await d.settleDeck(11);
d.zoom().fire("click");
const grid1 = d.grid();
ok(!!grid1, "the toggle puts the grid on the glass");
ok(grid1.scrollTop === 2 * 800, "and opens on the page that holds the card, not page zero");
const page2 = grid1.children[2];
ok(page2?.querySelectorAll(".bslot").map(s => s.getAttribute("data-pk")).join()
  === "p8,p9,p10,p11",
  "whose four tiles are the posts of that page, in order");
ok(grid1.querySelectorAll(".bpage").length === 4,
  "every page is a shell from the first frame, so the offset is real");

// ------------------------------------------------------------ close on a card
d.zoom().fire("click");
ok(d.grid() === null, "pressing 2× takes the grid down again");
ok(d.stage.scrollTop === 8 * 800,
  "and the deck lands on the page's top-left card, not where the grid was opened");
ok(d.zoom().textContent === "1×", "the control goes back to naming the deck's mode");

// --------------------------------------------------------------- the tiles
// Re-open over a card that carries a film: the tile is the still, and nothing
// in the grid is a player.
d.zoom().fire("click");
const grid2 = d.grid();
ok(grid2.querySelectorAll("video").length === 0,
  "the grid contains no <video> at all: four players is what this view must not be");
ok(grid2.children[2].querySelectorAll("img.bmedia").length === 4,
  "each tile of the page is an <img> of the post's own thumb");
ok(grid2.children[2].querySelector("img.bmedia")?.getAttribute("src") === "/t8",
  "and the picture is the post's, not someone else's");
ok(d.stage.querySelectorAll("video").length > 0,
  "while the deck it covers still holds the films it was showing");
d.stop();

// ------------------------------------------------- the still, not the film
// `?size=t` is the poster when there is one and the video file when there is
// not, so a cell that renders its `thumb` regardless downloads the film.
const mixed = await mount(6, {}, feedOf([
  post(0, { resources: [{ idx: 0, type: "image", thumb: "/t0", full: "/f0" }] }),
  post(1),
  post(2, { resources: [{ idx: 0, type: "video", thumb: "/t2", full: "/v2",
                          poster: false }] }),
  post(3, { resources: [{ idx: 0, type: "image", full: "/f3" }] }),
  post(4, { resources: [{ idx: 0, type: "video", thumb: "/t4", full: "/v4",
                          poster: true },
                        { idx: 1, type: "image", thumb: "/t4b", full: "/f4b" }] }),
  post(5),
]));
mixed.zoom().fire("click");
const mg = mixed.grid();
const mpage = k => mg.children[k];
const mcell = k => mpage(0).querySelectorAll(".bslot")[k].querySelector(".bslot-pic");
const mtile = k => mpage(0).querySelectorAll(".bslot")[k];
ok(mcell(0).querySelector("img")?.getAttribute("src") === "/t0"
  && !mcell(0).querySelector(".bfail"),
  "a photo's tile is its own thumb");
ok(mcell(1).querySelector("img")?.getAttribute("src") === "/t1"
  && !mcell(1).querySelector(".bfail"),
  "a film with a poster shows the poster, as a picture");
ok(mcell(2).querySelector("img") === null,
  "a film with no poster draws no <img>: its thumb is the video file");
ok(mcell(2).querySelector(".bfail")?.textContent === STR.imgFailed,
  "and it says so in the deck's own sentence");
ok(mcell(3).querySelector("img")?.getAttribute("src") === "/f3",
  "a photo with no thumb still shows its full picture");
ok(mtile(0).getAttribute("aria-label") === "maria0 — φωτό",
  "one picture: the name and what it is");
ok(mpage(1).querySelectorAll(".bslot")[0].getAttribute("aria-label")
  === `maria4 — ${STR.photoN(1, 2, STR.unitVideo)}`,
  "an album: the name, the kind and where the first picture sits");
// A 404 on one picture is one cell's sentence, not a dead tile.
const broken = mcell(1).querySelector("img");
broken.fire("error");
ok(mcell(1).querySelector("img") === null
  && mcell(1).querySelector(".bfail")?.textContent === STR.imgFailed,
  "a picture that 404s becomes the sentence, through the page's one listener");
// A tile swipe is that tile's; a page settle must not reset it.
const album = mpage(1).querySelectorAll(".bslot")[0];
const strip = album.querySelector(".bslot-pics");
strip.scrollLeft = 400;
dom.fire(strip, "scroll");
dom.settle(strip);
ok(album.querySelector(".bslot-pics") === strip && strip.scrollLeft === 400,
  "a drag on a tile's album is not a page event");
mg.scrollTop = mg.clientHeight;
dom.settle(mg);
ok(mpage(1).querySelectorAll(".bslot")[0] === album
  && mpage(1).querySelector(".bslot-pics")?.scrollLeft === 400,
  "and a page settle keeps the tile and its album where they were");
mixed.stop();

// --------------------------------------------------- a tap opens that post at 1×
// The deck's card list holds story cards too, so a tile's pk is looked up in
// `S.items`, never in the posts projection. This deck opens on a ring, which is
// what puts the two index spaces one apart.
const ring = {
  account: { pk: "a9", username: "rings", pic: "" },
  when: 1_700_000_000, count: 1, pending: false,
  resources: [{ idx: 0, type: "image", thumb: "/st", full: "/sf" }],
};
const tap = await mount(0, {
  "/api/browse/stories": () => ({ items: [ring] }),
  "/api/older": () => ({
    items: Array.from({ length: 12 }, (_, i) => post(300 + i)), next_cursor: null,
  }),
});
// No unseen posts, so the first paint is the ring alone; the older batch lands
// behind it, and that is the deck where index-in-S.items ≠ index-in-posts.
tap.stage.querySelector('[data-act="older"]')?.fire("click");
for (let i = 0; i < 4; i++) await new Promise(r => setTimeout(r, 0));
tap.zoom().fire("click");
const third = tap.grid().children[0].querySelectorAll(".bslot")[2];
ok(third.getAttribute("data-pk") === "p302",
  "the page's third tile is the third post");
third.querySelector("img.bmedia").fire("click");
ok(tap.grid() === null, "a tap on a tile closes the grid");
ok(tap.stage.scrollTop === 3 * 800,
  "and lands on that post by its place in the deck — one story sits above it");
tap.zoom().fire("click");
const fourth = tap.grid().children[0].querySelectorAll(".bslot")[0];
fourth.querySelector(".bslot-who span").fire("keydown", { key: "Enter" });
ok(tap.grid() === null && tap.stage.scrollTop === 1 * 800,
  "Enter on a tile is the same request as the tap");
tap.stop();

// ------------------------------------------------------------------- the tail
// The end block fills the rest of its page; a full page gives it a page of its
// own. Either way there is no empty cell, at any size.
for (const n of [1, 2, 3, 9, 10, 11, 4, 8]) {
  const t = await mount(n);
  t.zoom().fire("click");
  const g = t.grid();
  const pages = g.children.length;
  // Walk to the last page the way a swipe would, so it is the page painted.
  g.scrollTop = (pages - 1) * 800;
  dom.settle(g);
  const last = g.children[pages - 1];
  const slots = last.querySelectorAll(".bslot");
  const lastPosts = n - (pages - 1) * 4;
  ok(!!last.querySelector(".bslot.is-tail"),
    `n=${n}: the last page holds the way further back`);
  ok(slots.length === lastPosts + 1,
    `n=${n}: its ${lastPosts || "no"} posts and the tail leave no empty cell`);
  ok(last.classList.contains("is-tail") === (lastPosts === 0),
    `n=${n}: ${lastPosts ? "the tail shares the page" : "the tail gets a page of its own"}`);
  ok(slots.at(-1).classList.contains("is-tail"),
    `n=${n}: and the tail's slot is the one marked as the tail`);
  t.stop();
}

// ----------------------------------------------------------- the way further
// The grid's end block is the deck's own: the same control, the same one path.
const o = await mount(1, {
  "/api/older": () => ({
    items: Array.from({ length: 10 }, (_, i) => post(100 + i)),
    next_cursor: null,
  }),
});
o.zoom().fire("click");
const olderBtn = o.grid()?.querySelector('[data-act="older"]');
ok(!!olderBtn, "the grid's last slot is the deck's end block");
calls.length = 0;
olderBtn.fire("click");
for (let i = 0; i < 4; i++) await new Promise(r => setTimeout(r, 0));
ok(calls.some(c => c.startsWith("GET /api/older")),
  "and pressing it fetches a batch through the deck's one load path");
o.stop();

// ---------------------------------------------------------------- teardown
// Leaving while the grid is up must take it down, listeners and all: the deck
// is removed on the next line.
const c = await mount(3);
c.zoom().fire("click");
const cg = c.grid();
ok(!!cg, "the grid is open before the teardown");
c.stop();
ok(c.root.querySelector(".bgrid") === null, "cleanup removes the grid with the deck");
ok((cg.handlers.scroll || []).length === 0,
  "and leaves no scroll listener on the removed scroller");
ok((cg.handlers.scrollend || []).length === 0,
  "nor a scrollend listener");
ok((cg.handlers.click || []).length === 0 && (cg.handlers.keydown || []).length === 0,
  "and the tile tap/key listeners go with it, so a re-open cannot stack them");
ok(!c.stage.classList.contains("is-behind"),
  "and the deck is not left hidden behind it");

// ------------------------------------------------------------------ keys
// Escape closes the view, not the mode. The sheet guard sits above both, and
// the grid gate sits above every other key.
{
  const k = await mount(12);
  k.zoom().fire("click");
  ok(!!k.grid(), "the grid is up before the key test");
  const before = exits.n;
  const press = key => dom.doc.fire("keydown", { key, preventDefault() {} });
  press("Escape");
  ok(k.grid() === null, "Escape over the grid takes the grid down");
  ok(exits.n === before, "and does not leave the mode");
  press("Escape");
  ok(exits.n === before + 1, "a second Escape does leave, because there is nothing to close");
}

// The grid's own keys page by four and never move the deck underneath.
{
  const k = await mount(12);          // 13 cells: four pages
  k.zoom().fire("click");
  const g = k.grid();
  const tile = g.children[0].querySelector(".bslot");
  const strip = tile.querySelector(".bslot-pics");
  strip.scrollLeft = 400;
  const at = () => g.scrollTop;
  const press = key => dom.doc.fire("keydown", { key, preventDefault() {} });
  press("ArrowDown");
  ok(at() === 800, "ArrowDown is one page down in the grid");
  dom.settle(g);
  press("ArrowDown");
  ok(at() === 1600, "and another press is the page after it");
  dom.settle(g);
  press("Home");
  ok(at() === 0, "Home is the first page");
  dom.settle(g);
  press("End");
  ok(at() === 3 * 800, "End is the last page");
  dom.settle(g);
  // The end block's own button owns its keys: the grid must let Space through
  // instead of preventDefault-ing it into a page that does nothing.
  const older = g.querySelector('[data-act="older"]');
  const ev = { key: " ", target: older, preventDefault() { ev.hit = true; } };
  dom.doc.fire("keydown", ev);
  ok(!!older && !ev.hit && at() === 3 * 800,
    "Space on the tail's own button is the button's press, not a page turn");
  ok(tile.querySelector(".bslot-pics") === strip && strip.scrollLeft === 400,
    "no page key reached a tile's album");
  press("ArrowRight");
  ok(strip.scrollLeft === 400 && at() === 3 * 800,
    "a key the grid does not claim still pages nothing and moves no album");
  ok(k.stage.scrollTop === 0,
    "and none of them moved the deck hidden underneath (R13)");
  k.stop();
}

// ------------------------------------------------------- the glass is silent
// `visibility:hidden` does not stop media; the gate does. Opening the grid on a
// film pauses it, and a settle behind the grid starts nothing.
{
  const s = await mount(4);
  await s.settleDeck(0);              // card 0 is a film
  const v = s.stage.querySelector("video");
  ok(v?.plays === 1 && v.paused === false, "the deck plays the film on the glass");
  v.plays = 0;
  s.zoom().fire("click");
  ok(v.paused === true, "opening the grid pauses that film in place");
  dom.fire(s.stage, "scroll");
  dom.settle(s.stage);
  await new Promise(r => setTimeout(r, 0));
  ok(v.plays === 0, "no scroll behind the grid starts a film");
  s.stop();
}

// --------------------------------------------------- back at its own second
// The grid must not rewind: the film comes back where it was, and playing.
{
  const r = await mount(4);
  await r.settleDeck(0);
  const v = r.stage.querySelector("video");
  v.currentTime = 3.5;
  r.zoom().fire("click");
  ok(v.paused === true, "the grid pauses the film at 3.5s");
  r.zoom().fire("click");
  ok(v.currentTime === 3.5, "closing resumes it at its own time, not at zero");
  ok(v.paused === false, "and the film is playing again");
  r.stop();
}
// The capture is unconditional: a film the reader had paused themselves is not
// started by the grid closing — the transport is their press, not ours.
{
  const q = await mount(4);
  await q.settleDeck(0);
  const v = q.stage.querySelector("video");
  v.currentTime = 2;
  v.pause();
  q.zoom().fire("click");
  q.zoom().fire("click");
  ok(v.paused === true && v.currentTime === 2,
    "a film the reader had paused comes back paused, at its own second");
  q.stop();
}

// ------------------------------------------------------------- teardown, live
// Leaving from the grid starts nothing on a page that is removed a line later.
{
  const t = await mount(4);
  await t.settleDeck(0);
  const v = t.stage.querySelector("video");
  v.plays = 0;
  t.zoom().fire("click");
  t.stop();
  ok(v.plays === 0, "cleanup over the grid starts no film");
  ok(t.root.querySelector(".bgrid") === null, "and leaves no grid behind");
}
// The exit control can be pressed while the grid is up: that is the same
// teardown, and it must not start a film on the way out either.
{
  const x = await mount(4);
  await x.settleDeck(0);
  const v = x.stage.querySelector("video");
  v.plays = 0;
  const before = exits.n;
  x.zoom().fire("click");
  x.root.querySelector('[data-act="exit"]').fire("click");
  ok(v.plays === 0, "the exit control over an open grid starts no film");
  ok(exits.n === before + 1 && x.root.querySelector(".bgrid") === null,
    "and takes the grid and the deck down together");
}

// ------------------------------------------------------------ the tail's state
// A batch that brought nothing is the tail's answer, and the grid draws it.
{
  const z = await mount(3, { "/api/older": () => ({ items: [], next_cursor: null }) });
  z.zoom().fire("click");
  const g = z.grid();
  const slot = () => g.querySelector(".bslot.is-tail");
  ok(!!slot()?.querySelector('[data-act="older"]'),
    "the grid's tail starts with the way further back");
  slot().querySelector('[data-act="older"]').fire("click");
  await new Promise(r => setTimeout(r, 0));
  ok(slot()?.textContent.includes(STR.noOlder),
    "a batch of nothing turns the grid's tail into the sentence, not a dead button");
  z.stop();
}
// The same batch can end on the deck's own end block while the grid is up: one
// owner per tail means both are repainted by the same call.
{
  const z = await mount(3, { "/api/older": () => ({ items: [], next_cursor: null }) });
  z.zoom().fire("click");
  const g = z.grid();
  z.stage.querySelector('[data-act="older"]').fire("click");
  await new Promise(r => setTimeout(r, 0));
  ok(g.querySelector(".bslot.is-tail")?.textContent.includes(STR.noOlder),
    "and a batch that ended on the deck's tail repaints the grid's too");
  z.stop();
}
// A failed batch is the deck's sentence in the grid's tail, and the way back is
// still pressable — that is what a retry is here.
{
  const f = await mount(3, { "/api/older": () => { throw new Error("nope"); } });
  f.zoom().fire("click");
  const g = f.grid();
  g.querySelector('.bslot.is-tail [data-act="older"]').fire("click");
  await new Promise(r => setTimeout(r, 0));
  ok(!!g.querySelector(".bslot.is-tail")?.textContent.includes(STR.failed),
    "a failed batch says so in the grid's tail");
  ok(!!g.querySelector('.bslot.is-tail [data-act="older"]'),
    "and the press that failed can be made again");
  f.stop();
}
// A failed unseen run is the one case with a real retry control, and the grid
// draws the deck's own block rather than a spinner for ever.
{
  const r = await mount(0, { "/api/feed": () => { throw new Error("nope"); } });
  r.zoom().fire("click");
  ok(!!r.grid()?.querySelector('.bslot.is-tail [data-act="retry"]'),
    "a failed unseen run puts the deck's retry button inside the grid's tail");
  r.stop();
}

// ------------------------------------------------------- the unseen run, hungry
// `activate`/`prefetch` are gated while the grid is up, so without a settle-time
// prefetch the grid's tail could say «Φορτώνω…» for ever.
{
  const p = await mount(3, {
    "/api/feed": path => (path.includes("cursor=c1")
      ? { items: [post(10), post(11)], next_cursor: null, tail_cursor: "1_10" }
      : { items: [post(0), post(1), post(2)], next_cursor: "c1",
          tail_cursor: "1_0" }),
  });
  p.zoom().fire("click");
  const g = p.grid();
  ok(g.children.length === 1, "three posts are one page, with the tail on it");
  calls.length = 0;
  dom.settle(g);                       // settled on the only, and last, page
  await new Promise(r => setTimeout(r, 0));
  ok(calls.filter(c => c.startsWith("GET /api/feed")
    && c.includes("cursor=c1")).length === 1,
    "settling on the last page asks for the next one, once");
  ok(g.children.length === 2, "and the page that arrived is in the grid");
  ok(g.children[0].querySelectorAll(".bslot").map(s => s.getAttribute("data-pk")).join()
    === "p0,p1,p2,p10",
    "with the arrival painted into the page the reader is on, not only the deck");
  ok(!!g.children[1].querySelector(".bslot.is-tail"),
    "and the tail moves to the page it now belongs to");
  p.stop();
}

// A batch landing under the open grid appends pages. It must not rebuild the
// pages the reader is not looking at: their albums are the reader's own state,
// and a rebuild resets every one of them to picture one (R3, R7).
{
  const q = await mount(12, {
    "/api/feed": path => (path.includes("cursor=c1")
      ? { items: Array.from({ length: 6 }, (_, i) => post(40 + i)),
          next_cursor: null, tail_cursor: "1_40" }
      : { items: Array.from({ length: 12 }, (_, i) => post(i)),
          next_cursor: "c1", tail_cursor: "1_0" }),
  });
  q.zoom().fire("click");
  const g = q.grid();
  const page0 = g.children[0];
  const tile0 = page0.querySelector(".bslot");
  g.scrollTop = 3 * 800;               // the last page, where the batch lands
  dom.settle(g);
  await new Promise(r => setTimeout(r, 0));
  ok(g.children.length > 4, "a batch past the last page adds pages");
  ok(g.children[0] === page0 && page0.querySelector(".bslot") === tile0,
    "and the pages the reader is not on keep their own tiles");
  q.stop();
}

// A batch repaints the page it lands on; the album the reader swiped there is
// still theirs afterwards (R3, R7).
{
  const many = Array.from({ length: 10 }, (_, i) => post(i, i === 8
    ? { resources: [
        { idx: 0, type: "video", thumb: "/t8", full: "/v8", poster: true },
        { idx: 1, type: "video", thumb: "/t8b", full: "/v8b", poster: true },
      ] }
    : {}));
  const q = await mount(10, {
    "/api/feed": path => (path.includes("cursor=c1")
      ? { items: Array.from({ length: 6 }, (_, i) => post(40 + i)),
          next_cursor: null, tail_cursor: "1_40" }
      : { items: many, next_cursor: "c1", tail_cursor: "1_0" }),
  });
  q.zoom().fire("click");
  const g = q.grid();
  g.scrollTop = 2 * 800;               // the last page: p8, p9 and the tail
  dom.settle(g);
  const strip = g.children[2].querySelector('.bslot[data-pk="p8"] .bslot-pics');
  strip.scrollLeft = 400;
  await new Promise(r => setTimeout(r, 0));
  dom.settle(g);                       // the prefetch lands while we are here
  await new Promise(r => setTimeout(r, 0));
  const after = g.children[2].querySelector('.bslot[data-pk="p8"] .bslot-pics');
  ok(g.children[2].querySelectorAll(".bslot").length === 4,
    "the batch fills the page the reader is on");
  ok(after?.scrollLeft === 400,
    "and the album they swiped there is where they left it");
  q.stop();
}

// ------------------------------------------------- the card that comes back
// Closing marks the returned card through the deck's own `activate`, once, and
// nothing while the grid is up (that is P5's job).
{
  const m = await mount(12);
  await m.settleDeck(0);
  m.zoom().fire("click");
  const g = m.grid();
  g.scrollTop = 800;                   // page 1 is p4..p7
  dom.settle(g);
  await new Promise(r => setTimeout(r, 0));
  ok(seen.length >= 1 && !seen.includes("p4"),
    "settling a grid page marks nothing: the grid does not call markSeenLocally");
  seen.length = 0;
  m.zoom().fire("click");
  ok(seen.join() === "p4",
    "closing marks the page's top-left card seen, once, through activate");
  m.stop();
}

// ------------------------------------------------------------------ the dwell
// P5, R9 and R10: a page counts as seen only if it stays on the glass for
// `VIEW_MS` (1000 ms). Real timers, no clock stub: each check waits a little
// past that, and the section is kept to ~8 s of wall clock.
{
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const VISIT = 1050;                   // VIEW_MS plus room for the timer queue
  const settleOn = (view, p) => {
    const g = view.grid();
    g.scrollTop = p * g.clientHeight;
    dom.settle(g);
    return g;
  };
  const pagePks = (g, p) => g.children[p].querySelectorAll(".bslot[data-pk]")
    .map(s => s.getAttribute("data-pk")).join();
  // The deck writes its place in `sessionStorage`; the fake DOM has none.
  const store = {
    m: new Map(),
    getItem(k) { return this.m.has(k) ? this.m.get(k) : null; },
    setItem(k, v) { this.m.set(k, String(v)); },
    removeItem(k) { this.m.delete(k); },
  };

  // 1. A settled page marks exactly its four pks, once each. Page 2 is used
  // because the mount's own `activate()` has already marked card 0.
  {
    const a = await mount(12);
    a.zoom().fire("click");
    settleOn(a, 2);                     // p8..p11, never on the deck's glass
    seen.length = 0;                    // from here only the dwell can write
    await wait(VISIT);
    ok(seen.join() === "p8,p9,p10,p11",
      "P5: a page that stays VIEW_MS marks its own four posts, in page order");
    a.stop();
  }

  // 2. A flip at 300 ms marks nothing. Read after the abandoned page's deadline
  // (1000 ms) but before the landed page's own dwell (300 + 1000).
  {
    const b = await mount(12);
    b.zoom().fire("click");
    dom.settle(b.grid());
    seen.length = 0;
    await wait(300);
    dom.doc.fire("keydown", { key: "ArrowDown", preventDefault() {} });
    const g = b.grid();
    dom.settle(g);
    ok(g.scrollTop === 800, "P5: the flip is one page down (a key pages by four)");
    await wait(750);                    // t≈1050: the page left behind is due
    ok(seen.length === 0, "P5: a page left after 300 ms marks nothing");
    b.stop();
  }

  // 3. A drag marks nothing. A drag is a run of scroll events, and the page
  // under it is back on page 2 when the dwell armed by the open comes due — so
  // the only thing that can keep the four unmarked is the cancel itself.
  {
    const c = await mount(12);
    c.zoom().fire("click");
    const g = settleOn(c, 2);
    seen.length = 0;
    const at = 2 * g.clientHeight;
    for (let i = 0; i < 12; i++) {
      // out to page 3 and back twice, then a wobble on page 2 itself
      g.scrollTop = i < 4 ? (i % 2 ? at : 3 * g.clientHeight) : at + (i % 2) * 40;
      dom.fire(g, "scroll");
      await wait(85);
    }
    ok(seen.length === 0,
      "P5: a drag that scrolls and returns marks nothing, even a second long");
    c.stop();
  }

  // 4. A tile's album scroll is not a page movement: it does not cancel. This
  // also covers the dwell `openGrid` itself arms — there is no grid settle in
  // this check, only the open.
  {
    const e = await mount(12);
    await e.settleDeck(4);              // page 1's top-left is the deck's own mark
    e.zoom().fire("click");             // opening on page 1 is the settle
    const g = e.grid();
    seen.length = 0;
    const strip = g.children[1].querySelector(".bslot-pics");
    strip.scrollLeft = 400;
    dom.fire(strip, "scroll");
    await wait(VISIT);
    ok(seen.join() === "p5,p6,p7",
      "P5: opening the grid arms the page's dwell, and a tile's album scroll does not cancel it");
    e.stop();
  }

  // 5. Closing before VIEW_MS marks exactly the card that comes back — through
  // the deck's own `activate()` — and not the page's four. The timer is cleared
  // on the way out, and the `!G.open` guard makes a stray one a no-op anyway.
  {
    const f = await mount(12);
    f.zoom().fire("click");
    settleOn(f, 2);
    seen.length = 0;
    await wait(300);
    f.zoom().fire("click");             // 1× at 300 ms
    ok(seen.join() === "p8",
      "P5: closing before VIEW_MS marks one post, the returned card, not four");
    f.stop();
  }

  // 6. Posts already seen are skipped, one queue entry each — and 7. the dwell
  // remembers a real pk for the page, never `"undefined"`.
  globalThis.sessionStorage = store;
  {
    const p = await mount(12);
    await p.settleDeck(8);              // the deck's own marks: p8 …
    await p.settleDeck(9);              // … and p9
    p.zoom().fire("click");
    settleOn(p, 2);
    store.removeItem("00sgram.at");     // only the dwell may write it now
    seen.length = 0;
    await wait(VISIT);
    ok(seen.join() === "p10,p11",
      "P5: the page's two already-seen posts are not queued again");
    ok(store.getItem("00sgram.at") === "p8",
      "P5: and the dwell remembers the page's first pk, seen or not");
    p.stop();
  }
  {
    const t = await mount(12);
    t.zoom().fire("click");
    const g = settleOn(t, 3);           // twelve posts: page 3 is the tail alone
    ok(pagePks(g, 3) === "", "P5: page 3 holds no posts, only the tail");
    store.removeItem("00sgram.at");
    seen.length = 0;
    await wait(VISIT);
    ok(seen.length === 0 && store.getItem("00sgram.at") !== "undefined",
      "P5: a tail-only page marks nothing and remembers no \"undefined\"");
    t.stop();
  }
  delete globalThis.sessionStorage;

  // 8. A batch that refills the page under the reader is not marked by the
  // dwell that was armed before it: the repaint drops that timer, and the page
  // now on the glass re-arms (its mark lands after this window).
  {
    const r = await mount(12, {
      "/api/older": () => ({
        items: Array.from({ length: 10 }, (_, i) => post(12 + i)), next_cursor: null,
      }),
    });
    r.zoom().fire("click");
    const g = settleOn(r, 3);           // the tail's page: four empty cells
    seen.length = 0;
    await wait(300);                    // the dwell armed here is due at 1000
    g.querySelector('.bslot.is-tail [data-act="older"]').fire("click");
    for (let i = 0; i < 4; i++) await new Promise(res => setTimeout(res, 0));
    ok(pagePks(g, 3) === "p12,p13,p14,p15",
      "P5: the batch refilled page 3 with posts that were never on the glass");
    await wait(750);                    // t≈1050: the pre-batch deadline is past
    ok(seen.length === 0,
      "P5: and none of them is marked by the dwell the repaint replaced");
    r.stop();
  }
}

console.log(fail ? `\n${fail} FAILED` : "\nall ok");
process.exit(fail ? 1 : 0);
