"""The grid's page geometry in a real browser, because a fake DOM cannot lay out.

The 2x2 is a CSS Grid of four cells and a scroll-snap column of pages. Nothing
in `tests/feed_grid_check.mjs` can see whether the tail lands in the fourth cell
or is pushed into an implicit third row — that mistake was made once and only
Chromium caught it. So this pass builds the real `style.css` plus the real slot
markup for every awkward stream size and measures where the cells actually are.

    ~/venvs/00sgram/bin/python tests/grid_probe.py

No server, no login, no database: a temp file and the shipped stylesheet.
"""
import pathlib

from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
CSS = (ROOT / "app/static/style.css").read_text()

PAGE = """<!doctype html><meta name=viewport content="width=device-width">
<html><head><style>{css}</style></head>
<body><div class="browse"><div class="bgrid" id="grid">{pages}</div></div></body></html>"""

SLOT = ('<div class="bslot" data-k="{k}"><div class="bslot-pics">'
        '<div class="bslot-pic"><img class="bmedia" src="data:,"></div></div>'
        '<p class="bslot-who"><span>{k}</span></p></div>')
TAIL = ('<div class="bslot is-tail"><div class="bend"><p class="bdone">'
        'Τα νέα τελείωσαν.</p><button type="button">Παλαιότερα…</button>'
        '</div></div>')

fail = 0


def ok(cond, msg):
    global fail
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fail += 1


def pages_for(n):
    """The same rule the deck uses: four posts a page, the tail in the first free
    cell, and a page of its own when the last page of posts is full."""
    out, i = [], 0
    while i < n:
        four = list(range(i, min(i + 4, n)))
        html = "".join(SLOT.format(k=f"p{k}") for k in four)
        if len(four) < 4:
            html += TAIL
        out.append(html)
        i += 4
    if not out or n % 4 == 0:
        out.append(TAIL)
    return out


def measure(page):
    """Rect of every slot on its page, page rect, and the grid's own box."""
    return page.evaluate("""() => [...document.querySelectorAll('.bpage')].map(pg => {
        const pr = pg.getBoundingClientRect();
        return {
          top: Math.round(pr.top), h: Math.round(pr.height),
          slots: [...pg.querySelectorAll('.bslot')].map(s => {
            const r = s.getBoundingClientRect();
            return { k: s.dataset.k || 'tail', x: Math.round(r.left),
                     y: Math.round(r.top - pr.top), w: Math.round(r.width),
                     h: Math.round(r.height),
                     tail: s.classList.contains('is-tail') };
          }),
        };
    })""")


with sync_playwright() as pw:
    # The app's own dev machine has Chrome; the bundled Playwright browser may
    # not be downloaded, and this pass must not need a network install.
    browser = pw.chromium.launch(channel="chrome")
    # Both sizes the project measures: an iPhone and the smallest glass it supports.
    for width, height in ((390, 844), (320, 568)):
        page = browser.new_page(viewport={"width": width, "height": height})
        for n in (0, 1, 2, 3, 4, 5, 8, 9, 10, 11, 64):
            html = PAGE.format(css=CSS, pages="".join(
                f'<div class="bpage">{h}</div>' for h in pages_for(n)))
            page.set_content(html)
            pages = measure(page)
            tail_on_last = any(s["tail"] for s in pages[-1]["slots"])
            ok(tail_on_last, f"{width}px n={n}: the last page carries the tail")
            ok(pages[-1]["h"] == pages[0]["h"],
               f"{width}px n={n}: every page is one glass tall")
            # No implicit third row: every slot must sit in one of two rows.
            rows = {round(s["y"] / (pages[0]["h"] / 2)) for s in
                    (s for pg in pages for s in pg["slots"])}
            ok(rows <= {0, 1}, f"{width}px n={n}: no slot pushed into a third row")
            # The tail is on the glass, not scrolled out of its own page.
            last = pages[-1]["slots"][-1]
            ok(last["y"] + last["h"] <= pages[-1]["h"] + 2,
               f"{width}px n={n}: the tail sits inside its page")
            # Each page is exactly four cells wide, so a full page fills it.
            full = [s for s in pages[0]["slots"]]
            if n >= 4:
                ok(len(full) == 4, f"{width}px n={n}: a full page has four cells")
        page.close()
    browser.close()

print("all ok" if not fail else f"{fail} FAIL")
raise SystemExit(1 if fail else 0)
