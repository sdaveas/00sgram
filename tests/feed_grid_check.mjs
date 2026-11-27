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
  exit: () => {},
  markSeenLocally: pk => state.feed.seenLocal.add(pk),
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
// makes every post a film. That is the case where a missing rule would show.
const post = i => ({
  pk: `p${i}`, account: { pk: "a1", username: `maria${i}`, pic: "" },
  kind: "photo", taken_at: 1_700_000_000 - i, caption: "", seen: false,
  liked: false,
  resources: [{ idx: 0, type: "video", thumb: `/t${i}`, full: `/v${i}` }],
});

const feed = n => ({
  items: Array.from({ length: n }, (_, i) => post(i)),
  next_cursor: null, tail_cursor: "1_1",
});

const mount = async (n, extra = {}) => {
  // Each mount is a fresh page load: nothing is seen yet.
  state.feed.seenLocal = new Set();
  api = { "/api/feed": () => feed(n), ...extra };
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
ok(!c.stage.classList.contains("is-behind"),
  "and the deck is not left hidden behind it");

console.log(fail ? `\n${fail} FAILED` : "\nall ok");
process.exit(fail ? 1 : 0);
