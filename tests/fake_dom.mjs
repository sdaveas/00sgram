// A tiny DOM for the deck checks. There is no browser in this repo, so this is
// the only way to move a card before shipping.
//
// The deck scrolls instead of stepping, so the fake has to be a scroller: a
// tiny HTML parser and selector engine, an element that can hold children, and
// a scroll offset it can be asked about. A string of innerHTML cannot tell
// "which card is on the glass" from "which cards exist", and that is the whole
// question the checks ask.
//
// Geometry is a model, not a layout: heights are read from `data-h`, then
// `style.height` in px, then `100%` against the nearest ancestor that knows its
// height, otherwise inherited from the parent. The root (and document.body)
// uses the `clientHeight` option. That is enough for scroll offsets, and it
// means a slide can claim its own height without a CSS engine.
import assert from "node:assert/strict";

const VOID = new Set(["img", "input", "br", "hr", "meta", "link", "source"]);
const kebab = s => s.replace(/[A-Z]/g, c => `-${c.toLowerCase()}`);

function compile(sel) {
  return String(sel).trim().split(/\s+/).map(part => {
    const out = [];
    const tag = part.match(/^[a-zA-Z][\w-]*/);
    let rest = part;
    if (tag) { out.push({ tag: tag[0].toLowerCase() }); rest = part.slice(tag[0].length); }
    for (const m of rest.matchAll(/\.([\w-]+)|\[([\w-]+)(?:=(?:"([^"]*)"|([^\]]*)))?\]/g)) {
      if (m[1]) out.push({ cls: m[1] });
      else out.push({ attr: m[2], val: m[3] ?? m[4] ?? null });
    }
    return out;
  });
}

function matchesTokens(el, tokens) {
  if (typeof el === "string") return false;
  return tokens.every(t => (t.tag ? el.tag === t.tag
    : t.cls ? el.classes.has(t.cls)
      : (t.attr in el.attrs && (t.val === null || el.attrs[t.attr] === t.val))));
}

function descendants(el, out = []) {
  for (const child of el.children) {
    if (typeof child === "string") continue;
    out.push(child);
    descendants(child, out);
  }
  return out;
}

function serialize(nodes) {
  return nodes.map(n => {
    if (typeof n === "string") return n;
    const attrs = [];
    if (n.classes.size) attrs.push(`class="${[...n.classes].join(" ")}"`);
    for (const [k, v] of Object.entries(n.attrs)) if (k !== "class") attrs.push(`${k}="${v}"`);
    const open = `<${n.tag}${attrs.length ? " " + attrs.join(" ") : ""}>`;
    return VOID.has(n.tag) ? open : `${open}${serialize(n.children)}</${n.tag}>`;
  }).join("");
}

function parseStyle(text) {
  const out = {};
  for (const decl of String(text).split(";")) {
    const at = decl.indexOf(":");
    if (at > 0) out[decl.slice(0, at).trim()] = decl.slice(at + 1).trim();
  }
  return out;
}

export function makeDom({ clientHeight = 800, clientWidth = 400 } = {}) {
  const px = v => {
    const n = parseFloat(v);
    return Number.isFinite(n) ? n : null;
  };

  // The height an element states outright, or "%" for a percentage. Inherited
  // heights are not stated here; they are resolved by walking up in heightOf.
  const ownHeight = el => {
    if (!el) return null;
    const dh = el.attrs?.["data-h"];
    if (dh != null && dh !== "") {
      const n = px(dh);
      if (n != null) return n;
    }
    const sh = el.style?.height;
    if (typeof sh === "string") {
      const t = sh.trim();
      if (t === "100%") return "%";
      const m = t.match(/^(-?\d+(?:\.\d+)?)px$/);
      if (m) return Number(m[1]);
    }
    if (!el.parentNode) return clientHeight;
    return null;
  };

  const heightOf = el => {
    const own = ownHeight(el);
    if (own === "%") {
      for (let p = el.parentNode; p; p = p.parentNode) {
        const ph = ownHeight(p);
        if (typeof ph === "number") return ph;
      }
      return clientHeight;
    }
    if (typeof own === "number") return own;
    if (!el.parentNode) return clientHeight;
    return heightOf(el.parentNode);
  };

  const ownWidth = el => {
    if (!el) return null;
    const dw = el.attrs?.["data-w"];
    if (dw != null && dw !== "") {
      const n = px(dw);
      if (n != null) return n;
    }
    const sw = el.style?.width;
    if (typeof sw === "string") {
      const t = sw.trim();
      if (t === "100%") return "%";
      const m = t.match(/^(-?\d+(?:\.\d+)?)px$/);
      if (m) return Number(m[1]);
    }
    if (!el.parentNode) return clientWidth;
    return null;
  };

  const widthOf = el => {
    const own = ownWidth(el);
    if (own === "%") {
      for (let p = el.parentNode; p; p = p.parentNode) {
        const pw = ownWidth(p);
        if (typeof pw === "number") return pw;
      }
      return clientWidth;
    }
    if (typeof own === "number") return own;
    if (!el.parentNode) return clientWidth;
    return widthOf(el.parentNode);
  };

  function parseHTML(html) {
    const root = [];
    const stack = [root];
    for (const tok of String(html ?? "").match(/<[^>]+>|[^<]+/g) || []) {
      const top = stack[stack.length - 1];
      if (tok.startsWith("</")) {
        if (stack.length > 1) stack.pop();
        continue;
      }
      if (tok.startsWith("<")) {
        const name = (tok.match(/^<\s*([a-zA-Z][\w-]*)/) || [])[1];
        if (!name) continue;
        const tag = name.toLowerCase();
        const el = new El(tag);
        const rest = tok.slice(1 + name.length).replace(/\/?>$/, "").trim();
        for (const a of rest.matchAll(/([\w:-]+)(?:="([^"]*)")?/g))
          el.setAttribute(a[1], a[2] ?? "");
        top.push(el);
        el.parentNode = null;
        if (!VOID.has(tag) && !tok.endsWith("/>")) stack.push(el.children);
        continue;
      }
      if (tok.trim()) top.push(tok);
    }
    const adopt = nodes => {
      for (const n of nodes) {
        if (typeof n === "string") continue;
        n.parentNode = null;
        adopt(n.children);
      }
    };
    adopt(root);
    // Parent links are rebuilt on append, so a parsed subtree only needs its own.
    const link = (nodes, parent) => nodes.forEach(n => {
      if (typeof n === "string") return;
      n.parentNode = parent;
      link(n.children, n);
    });
    link(root, null);
    return root;
  }

  class El {
    constructor(tag) {
      this.tag = tag;
      this.tagName = String(tag).toUpperCase();
      this.attrs = {};
      this.children = [];
      this.parentNode = null;
      this.handlers = Object.create(null);
      this.classes = new Set();
      this.hidden = false;
      this.disabled = false;
      this.style = {};
      // <video>
      this.paused = true;
      this.readyState = 0;      // nothing decoded until `load` fetches it
      this.currentTime = 0;
      this.muted = false;
      this.loop = false;
      this.duration = NaN;
      this.plays = 0;
      // <input type=range>
      this.value = "0";
      // scrolling
      this.scrollTop = 0;
      this.scrollLeft = 0;
      const attrs = this.attrs;
      this.dataset = new Proxy({}, {
        get: (_, k) => attrs[`data-${kebab(k)}`],
        set: (_, k, v) => { attrs[`data-${kebab(k)}`] = String(v); return true; },
        has: (_, k) => `data-${kebab(k)}` in attrs,
      });
      this.classList = {
        add: c => this.classes.add(c),
        remove: c => this.classes.delete(c),
        contains: c => this.classes.has(c),
        toggle: (c, on) => {
          const want = on === undefined ? !this.classes.has(c) : !!on;
          if (want) this.classes.add(c); else this.classes.delete(c);
          return want;
        },
      };
    }
    get clientHeight() { return heightOf(this); }
    get clientWidth() { return widthOf(this); }
    get scrollHeight() {
      const kids = this.children.filter(c => typeof c !== "string");
      return kids.length ? kids.reduce((sum, c) => sum + c.clientHeight, 0) : this.clientHeight;
    }
    get scrollWidth() {
      const kids = this.children.filter(c => typeof c !== "string");
      return kids.length ? kids.reduce((sum, c) => sum + c.clientWidth, 0) : this.clientWidth;
    }
    get className() { return [...this.classes].join(" "); }
    set className(v) { this.classes = new Set(String(v).split(/\s+/).filter(Boolean)); }
    get innerHTML() { return serialize(this.children); }
    set innerHTML(v) { this.children = parseHTML(v); this.link(); }
    // Replacing a node in place, the way `paintPic` redraws the marks row.
    get outerHTML() { return serialize([this]); }
    set outerHTML(v) {
      const parent = this.parentNode;
      if (!parent) return;
      const at = parent.children.indexOf(this);
      const fresh = parseHTML(String(v));
      for (const n of fresh) if (typeof n !== "string") n.parentNode = parent;
      parent.children.splice(at, 1, ...fresh);
      parent.link();
    }
    get textContent() {
      return this.children.map(c => (typeof c === "string" ? c : c.textContent)).join("");
    }
    set textContent(v) { this.children = [String(v)]; }
    link() {
      for (const c of this.children) {
        if (typeof c === "string") continue;
        c.parentNode = this;
        c.link();
      }
      return this;
    }
    append(...nodes) {
      for (const n of nodes) {
        if (n.parentNode) n.parentNode.children = n.parentNode.children.filter(c => c !== n);
        n.parentNode = this;
        this.children.push(n);
      }
    }
    insertBefore(node, ref) {
      if (node.parentNode) node.parentNode.children = node.parentNode.children.filter(c => c !== node);
      const at = this.children.indexOf(ref);
      node.parentNode = this;
      if (at < 0) this.children.push(node); else this.children.splice(at, 0, node);
    }
    remove() {
      if (this.parentNode) this.parentNode.children =
        this.parentNode.children.filter(c => c !== this);
      this.parentNode = null;
    }
    focus() { this.focused = true; }
    setAttribute(k, v) {
      if (k === "class") { this.className = v; return; }
      this.attrs[k] = String(v);
      if (k === "style") this.style = parseStyle(v);
      // The platform mirrors these onto the element; a <video loop> really loops.
      if (this.tag === "video" && (k === "loop" || k === "muted" || k === "controls"))
        this[k] = true;
    }
    getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
    removeAttribute(k) { delete this.attrs[k]; }
    addEventListener(t, fn) { (this.handlers[t] ||= []).push(fn); }
    removeEventListener(t, fn) {
      this.handlers[t] = (this.handlers[t] || []).filter(f => f !== fn);
    }
    fire(t, ev = {}) {
      if (!ev.target) ev.target = this;
      if (!ev.preventDefault) ev.preventDefault = () => {};
      for (let node = this; node; node = node.parentNode)
        for (const fn of [...(node.handlers[t] || [])]) fn(ev);
      return ev;
    }
    querySelectorAll(sel) {
      const levels = compile(sel);
      let set = [this];
      for (const tokens of levels) {
        const next = [];
        for (const el of set)
          for (const d of descendants(el)) if (matchesTokens(d, tokens)) next.push(d);
        set = [...new Set(next)];
      }
      return [...new Set(set)];
    }
    querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
    closest(sel) {
      const tokens = compile(sel).at(-1);
      for (let node = this; node; node = node.parentNode)
        if (matchesTokens(node, tokens)) return node;
      return null;
    }
    scrollTo({ top, left } = {}) {
      // A browser never scrolls past its content: the offset stops where the
      // last screen ends. Without this a deck can "scroll" to a card that does
      // not exist and every reading after that is a lie.
      if (typeof top === "number")
        this.scrollTop = Math.max(0, Math.min(top,
          Math.max(0, this.scrollHeight - this.clientHeight)));
      if (typeof left === "number")
        this.scrollLeft = Math.max(0, Math.min(left,
          Math.max(0, this.scrollWidth - this.clientWidth)));
    }
    play() {
      this.plays += 1;
      this.paused = false;
      this.fire("play");
      return Promise.resolve();
    }
    pause() { if (!this.paused) { this.paused = true; this.fire("pause"); } }
    load() {
      this.loaded = true;
      // A real engine fetches, decodes, and only then says the first frame is
      // there. That is what playback waits for.
      this.readyState = 4;
      this.fire("canplay");
    }
  }

  const doc = new El("document");
  const html = new El("html");
  const body = new El("body");
  html.append(body);
  const document = {
    documentElement: html,
    body,
    createElement: tag => new El(tag),
    addEventListener: (t, fn, cap) => doc.addEventListener(t, fn, cap),
    removeEventListener: (t, fn, cap) => doc.removeEventListener(t, fn, cap),
  };
  const localStorage = { store: {}, getItem() { return null; }, setItem() {} };
  const matchMedia = q => ({
    matches: false, media: q,
    addEventListener() {}, removeEventListener() {},
    addListener() {}, removeListener() {},
  });
  const window = {
    document, localStorage, matchMedia,
    innerHeight: clientHeight, innerWidth: clientWidth,
    addEventListener() {}, removeEventListener() {},
  };

  globalThis.document = document;
  globalThis.localStorage = localStorage;
  globalThis.window = window;
  globalThis.matchMedia = matchMedia;

  const fire = (el, t, ev = {}) => el.fire(t, ev);
  // What the browser says when the scrolling stopped: the same dispatch path as
  // `fire`, so capture listeners on the scroller hear it.
  const settle = el => fire(el, "scrollend");

  return {
    document, window, localStorage, El, doc,
    fire, settle, matchMedia,
    parseHTML, serialize, compile, descendants, matchesTokens, VOID, kebab,
  };
}

// One runnable check for the geometry: `node tests/fake_dom.mjs`.
if (import.meta.main) {
  const d = makeDom();
  const stage = new d.El("div");
  stage.setAttribute("data-h", "800");
  stage.style.width = "400px";
  const tall = new d.El("div");
  tall.style.height = "600px";
  const full = new d.El("div");
  full.style.height = "100%";
  const inherited = new d.El("div");
  stage.append(tall, full, inherited);

  assert.equal(stage.clientHeight, 800, "data-h is the height");
  assert.equal(tall.clientHeight, 600, "style.height in px is the height");
  assert.equal(full.clientHeight, 800, "100% resolves against the ancestor");
  assert.equal(inherited.clientHeight, 800, "height is inherited otherwise");
  assert.equal(stage.scrollHeight, 2200, "scrollHeight sums the element children");

  stage.scrollTo({ top: 9e9, left: 9e9 });
  assert.equal(stage.scrollTop, 1400, "scrollTo clamps to scrollHeight - clientHeight");
  assert.equal(stage.scrollLeft, 800, "scrollLeft clamps against scrollWidth - clientWidth");

  let heard = 0;
  stage.addEventListener("scrollend", () => { heard += 1; });
  d.settle(stage);
  assert.equal(heard, 1, "settle dispatches scrollend through fire()");
  console.log("ok fake_dom");
}

