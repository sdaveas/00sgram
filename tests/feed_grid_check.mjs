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

console.log(fail ? `\n${fail} FAILED` : "\nall ok");
process.exit(fail ? 1 : 0);
