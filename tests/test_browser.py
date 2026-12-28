"""Plays the page in a real Chrome (B1 to B16, B18, B20, B21; the section on how it works, which has behaviours of its own: how B1 to B8). Tests run side by side, each in its own process with its own Chrome.

Usage: python3 tests/test_browser.py [class or class.test ...]"""
import base64, concurrent.futures, io, json, os, pathlib, subprocess, sys, tarfile, tempfile, threading, time, unittest

sys.path[:0] = [str(pathlib.Path(__file__).resolve().parent), str(pathlib.Path(__file__).resolve().parent.parent)]
import chrome, preview

TIMES = ["20:00", "20:20", "21:00", "23:12", "02:12", "06:10"]
COMMANDS = ["/plugin marketplace add Julio-Guerra/lodestar", "/plugin install lodestar@lodestar"]   # test_static checks them against the README
REPOSITORY = "https://github.com/Julio-Guerra/lodestar"
REFUSED = "Refused: the intent isn’t approved yet."

# Helpers the tests call in the page. They only look: nothing here changes what the page does.
LOOK = r"""
window.look = {
  // How visible an element really is: its own opacity times its ancestors', 0 when hidden or without a box.
  seen(e) { let o = 1; for (let n = e; n; n = n.parentElement) { const c = getComputedStyle(n); if (c.display === "none") return 0; o *= +c.opacity; }
    return getComputedStyle(e).visibility === "hidden" || !e.getClientRects().length ? 0 : o; },
  // A moment is only as visible as the faintest of its time, title and text.
  moments() { return [...document.querySelectorAll(".moment")].map(m => ({ time: m.querySelector(".clock").textContent, seen: Math.min(...[...m.children].map(look.seen)) })); },
  middle(i, part = 0.5) { const n = document.getElementById("night"), s = document.getElementById("stage").offsetHeight; return n.offsetTop + (i + part) / 6 * (n.offsetHeight - s); },
  stops() { return [0, ...[0, 1, 2, 3, 4, 5].map(i => look.middle(i)), document.getElementById("dawn").offsetTop, document.getElementById("install").offsetTop]; },
  under(id) { return document.getElementById(id).getBoundingClientRect().bottom + scrollY; },
  // From the top of the install screen to the end of the page, half a screen at a time.
  ending() { const out = [], end = document.documentElement.scrollHeight - innerHeight; for (let y = document.getElementById("install").offsetTop; y < end; y += innerHeight / 2) out.push(y); return [...out, end]; },

  // The pixels of the sky at a place of the screen. The sky must really be there: drawn, visible and covering the screen.
  sky(x, y, w, h) {
    const c = document.getElementById("sky"), r = c.getBoundingClientRect(), k = c.width / r.width;
    if (look.seen(c) < 1 || r.left > 0.5 || r.top > 0.5 || r.right < innerWidth - 0.5 || r.bottom < innerHeight - 0.5) throw new Error("the sky doesn't cover the screen");
    return c.getContext("2d").getImageData(Math.max(0, Math.round((x - r.left) * k)), Math.max(0, Math.round((y - r.top) * k)), Math.max(1, Math.round(w * k)), Math.max(1, Math.round(h * k)));   // a line half a pixel over the edge has no sky there
  },
  // The box, on the screen, around the pixels of a colour.
  find(test, y, h) {
    const d = look.sky(0, y, innerWidth, h), k = d.width / innerWidth; let l = 1e9, r = -1, t = 1e9, b = -1;
    for (let i = 0; i < d.data.length; i += 4) if (test(d.data[i], d.data[i + 1], d.data[i + 2])) { const px = i / 4 % d.width, py = Math.floor(i / 4 / d.width); l = Math.min(l, px); r = Math.max(r, px); t = Math.min(t, py); b = Math.max(b, py); }
    return r < 0 ? null : { left: l / k, right: (r + 1) / k, top: y + t / k, bottom: y + (b + 1) / k };
  },
  star() { return look.find((r, g, b) => r > 250 && g > 100 && g < 196 && b > 38 && b < 82, 0, innerHeight * 0.7); },
  lamp() { return look.find((r, g, b) => Math.abs(r - 255) < 5 && Math.abs(g - 205) < 5 && Math.abs(b - 120) < 5, innerHeight * 0.75, innerHeight * 0.25); },
  // The sky as small tiles, each the mean of its colours: a star that moved changes the tile it was in.
  tiles() { const d = look.sky(0, 0, innerWidth, innerHeight), n = Math.round(12 * d.width / innerWidth), out = [];
    for (let y = 0; y + n <= d.height; y += n) for (let x = 0; x + n <= d.width; x += n) { let r = 0, g = 0, b = 0; for (let j = y; j < y + n; j++) for (let i = x; i < x + n; i++) { const k = (j * d.width + i) * 4; r += d.data[k]; g += d.data[k + 1]; b += d.data[k + 2]; } out.push(r / n / n, g / n / n, b / n / n); }
    return out; },
  tint(x, y, w, h) { const d = look.sky(x, y, w, h).data, n = d.length / 4, s = [0, 0, 0]; for (let i = 0; i < d.length; i += 4) for (let j = 0; j < 3; j++) s[j] += d[i + j] / n; return s; },
  // How much the window of the house stands out from the wall beside it.
  glow(box) { const a = look.tint(box.left + 2, box.top + 2, box.right - box.left - 4, box.bottom - box.top - 4), b = look.tint(box.left - 7, box.top + 2, 4, box.bottom - box.top - 4); return Math.max(...a.map((v, i) => Math.abs(v - b[i]))); },

  // Every element with words of its own, and the pieces of text that are its own.
  own(e) { return [...e.childNodes].filter(n => n.nodeType === 3 && n.data.trim()); },
  all() { return [...document.body.querySelectorAll("*")].filter(e => !e.closest("template, script, style, svg, [data-when][hidden]") && look.own(e).length); },
  // Those with a place on the page, seen or not.
  texts() { return look.all().filter(e => e.getClientRects().length); },
  // Those without one, except the few left out on purpose: one of the three "How it works" links, and what makes no sense with JavaScript or without.
  missing() {
    const may = ["How it works", ...document.documentElement.classList.contains("js") ? ["Read"] : ["Play", "Gaps", "Approval", "Tests", "Mutants", "Reviews", "Evaluator", "Copy", "Copy"]];
    if (!document.querySelector("#log > [data-approved]")) may.push("You approved this.");
    return look.all().filter(e => !e.getClientRects().length).map(look.text).filter(t => { const i = may.findIndex(m => t === m || t.startsWith(m + " ")); if (i < 0) return true; may.splice(i, 1); return false; });
  },
  words() { return look.texts().filter(e => look.seen(e) >= 0.5); },
  text(e) { return e.textContent.trim().replace(/\s+/g, " "); },
  // The lines of an element's own text. A font's own box is taller than its line: keep only what the element itself covers.
  boxes(e) { const own = e.getBoundingClientRect();
    return look.own(e).flatMap(n => { const r = document.createRange(); r.selectNodeContents(n); return [...r.getClientRects()]; }).map(b => { const top = Math.max(b.top, own.top), bottom = Math.min(b.bottom, own.bottom); return { left: b.left, right: b.right, top, bottom }; }).filter(b => b.right - b.left > 1 && b.bottom > b.top); },
  colour(text) { const m = text.match(/[\d.]+/g).map(Number); return m.length > 3 && m[3] === 0 ? null : m.slice(0, 3); },
  paints(e) { const c = getComputedStyle(e); return e.localName === "canvas" || c.backgroundImage !== "none" || !!look.colour(c.backgroundColor); },
  // What is painted at a point, from the front to the back, including what lets clicks through (the sky does).
  layers(x, y) { const all = document.createElement("style"); all.textContent = "* { pointer-events: auto !important }"; document.head.append(all); const out = document.elementsFromPoint(x, y); all.remove(); return out; },
  // Whether an ancestor cuts a box. The transcript scrolls up and down inside its window, as in any terminal.
  cut(e, b) {
    const inside = e.id !== "view" && document.getElementById("view").contains(e);
    for (let n = e.parentElement; n && n !== document.body; n = n.parentElement) {
      if (getComputedStyle(n).overflow === "visible") continue;
      const r = n.getBoundingClientRect();
      if (b.left < r.left - 1 || b.right > r.right + 1 || !inside && (b.top < r.top - 1 || b.bottom > r.bottom + 1)) return true;
    }
    return false;
  },

  // What a reader would complain about on the screen as it stands.
  faults() {
    const out = [], W = document.documentElement.clientWidth, name = e => e.tagName.toLowerCase() + " \"" + look.text(e).slice(0, 32) + "\"";
    out.push(...look.missing().map(t => "missing: " + t.slice(0, 40)), ...look.faded());
    if (document.documentElement.scrollWidth > W) out.push("the page scrolls sideways: " + document.documentElement.scrollWidth + " > " + W);
    const view = document.getElementById("view"), port = view.getBoundingClientRect(), shown = [];
    for (const e of look.words()) {
      const inside = view.contains(e);
      if (getComputedStyle(e).overflow !== "visible" && e.scrollHeight > e.clientHeight + 1) out.push(name(e) + " is cut by its own box");
      if (e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).display !== "inline") out.push(name(e) + " is wider than its box");
      for (const b of look.boxes(e)) {
        if (look.cut(e, b)) out.push(name(e) + " is cut by the box around it");
        if (b.bottom <= 0 || b.top >= innerHeight || inside && (b.top < port.top - 1 || b.bottom > port.bottom + 1)) continue;
        if (b.left < -0.5 || b.right > W + 0.5) out.push(name(e) + " leaves the screen");
        const x = (b.left + b.right) / 2, y = (b.top + b.bottom) / 2;
        if (y > 0 && y < innerHeight) for (const over of look.layers(x, y)) {
          if (over === e || e.contains(over) || over.contains(e)) break;
          if (look.paints(over)) { out.push(name(e) + " is covered"); break; }
        }
        shown.push({ e, b });
      }
      if (e.closest(".js .moment") && look.seen(e) > 0.99) { const r = e.getBoundingClientRect(); if (r.top < 0 || r.bottom > innerHeight + 1) out.push(name(e) + " is cut by the edge of the screen"); }
    }
    for (let i = 0; i < shown.length; i++) for (let j = i + 1; j < shown.length; j++) {
      const { e, b } = shown[i], { e: f, b: c } = shown[j];
      if (e.contains(f) || f.contains(e)) continue;
      if (Math.min(b.right, c.right) - Math.max(b.left, c.left) > 2 && Math.min(b.bottom, c.bottom) - Math.max(b.top, c.top) > 5) out.push(name(e) + " and " + name(f) + " overlap");
    }
    for (const e of document.querySelectorAll("button, a")) {      // a link inside a sentence is as high as its line
      const r = e.getBoundingClientRect(), first = [...e.getClientRects()].find(q => q.width > 1) || r, x = (first.left + first.right) / 2, y = (first.top + first.bottom) / 2;   // a link may run over two lines
      if (look.seen(e) < 0.02 && e.contains(document.elementFromPoint(x, y))) out.push(name(e) + " can be pressed without being seen");
      if (look.seen(e) < 0.5) continue;
      if (r.height < 44 && getComputedStyle(e).display !== "inline") out.push(name(e) + " is less than 44 pixels high");
      if (look.cut(e, r)) out.push(name(e) + " is cut by the box around it");
      const card = e.closest("li, #window")?.getBoundingClientRect();
      if (card && (r.left < card.left || r.right > card.right || r.top < card.top || r.bottom > card.bottom)) out.push(name(e) + " leaves its card");
      if (y > 1 && y < innerHeight - 1 && !e.contains(document.elementFromPoint(x, y))) out.push(name(e) + " can't be pressed");
    }
    if (document.querySelector("#acts button") && look.unread()) out.push(look.unread());
    return [...new Set(out)];
  },
  // The session's words that are see-through or invisible: unlike the night's, they are there for good once their line has arrived.
  faded() { return look.texts().filter(e => e.closest("#window") && look.seen(e) < 0.99 && !e.closest("#log > *")?.getAnimations().length).map(e => look.text(e).slice(0, 40) + ": see-through"); },
  // The transcript's newest line, when it can't be read. It must be whole, or start at the top of the window when it is taller than that window.
  unread() {
    const line = document.getElementById("log").lastElementChild, port = document.getElementById("view").getBoundingClientRect(), r = line.getBoundingClientRect();
    const fine = r.height + 10 > port.height ? port.height >= 150 && r.top >= port.top - 1 && r.top <= port.top + 20 : r.top >= port.top - 1 && r.bottom <= port.bottom + 1;
    return fine ? "" : "the newest line can't be read: " + look.text(line).slice(0, 32);
  },

  light([r, g, b]) { return [r, g, b].map(v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }).reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0); },
  ratio(a, b) { const [dark, bright] = [look.light(a), look.light(b)].sort((p, q) => p - q); return (bright + 0.05) / (dark + 0.05); },
  // How much two pictures of the screen differ at a place: the contrast between their colours there, 0 outside the screen.
  async change(shown, hidden) {
    const [a, b] = await Promise.all([shown, hidden].map(async data => { const i = new Image(); i.src = "data:image/png;base64," + data; await i.decode(); const c = new OffscreenCanvas(i.width, i.height).getContext("2d"); c.drawImage(i, 0, 0); return c.getImageData(0, 0, i.width, i.height); }));
    const at = (p, x, y) => { const i = (Math.floor(y * p.width / innerWidth) * p.width + Math.floor(x * p.width / innerWidth)) * 4; return [...p.data.slice(i, i + 3)]; };
    return (x, y) => x < 0 || y < 0 || x >= innerWidth || y >= innerHeight ? 0 : look.ratio(at(a, x, y), at(b, x, y));
  },
  // How well the transcript's last line shows, from pictures with its words and without: its most solid strokes.
  async ink(shown, hidden) {
    const change = await look.change(shown, hidden), out = [];
    for (const b of look.boxes(document.getElementById("log").lastElementChild)) for (let y = b.top; y < b.bottom; y++) for (let x = b.left; x < b.right; x++) out.push(change(x, y));
    return out.sort((p, q) => q - p)[Math.floor(out.length * 0.02)] || 0;
  },
  // How well the ring around the focused element shows, from pictures with the ring and without: its weakest side.
  async ring(shown, hidden) {
    const change = await look.change(shown, hidden), r = document.activeElement.getBoundingClientRect(), c = getComputedStyle(document.activeElement);
    const middle = parseFloat(c.outlineOffset) + parseFloat(c.outlineWidth) / 2, left = r.left - middle, right = r.right + middle, top = r.top - middle, bottom = r.bottom + middle;
    // Fifteen points along a side. Three may be lost, where the ring crosses a letter of its own colour.
    const side = (x1, y1, x2, y2) => Array.from({ length: 15 }, (_, i) => { const t = 0.15 + i * 0.05, x = x1 + (x2 - x1) * t, y = y1 + (y2 - y1) * t; return change(x, y); }).sort((p, q) => p - q)[3];
    return Math.min(side(left, top, right, top), side(right, top, right, bottom), side(left, bottom, right, bottom), side(left, top, left, bottom));
  },
  // The lowest contrast of an element's text against every colour behind it: a panel, a gradient's ends, or each pixel of the sky.
  // The page needs no see-through colour, for its text or behind it, so one counts as unreadable instead of being measured as if it were solid.
  contrast(e, boxes = look.boxes(e)) {
    const solid = c => c.startsWith("rgb("), ink = getComputedStyle(e).color, ratio = c => look.ratio(look.colour(ink), c), behind = [];
    if (!solid(ink)) return 0;
    for (let n = e; n && n !== document.body; n = n.parentElement) behind.push(n);
    if (!document.documentElement.classList.contains("js")) behind.push(...document.elementsFromPoint((boxes[0].left + boxes[0].right) / 2, (boxes[0].top + boxes[0].bottom) / 2));   // no sky: the section below
    for (const n of behind) {
      const c = getComputedStyle(n), blend = c.backgroundImage.match(/rgb\([^)]*\)/g), flat = look.colour(c.backgroundColor);
      if (c.backgroundImage !== "none") return !blend || /(rgba|color|lab|lch|hsla?|hwb|url)\(/.test(c.backgroundImage) ? 0 : Math.min(...blend.map(b => ratio(look.colour(b))));
      if (flat) return solid(c.backgroundColor) ? ratio(flat) : 0;
    }
    let worst = 99;
    for (const b of boxes) { const d = look.sky(b.left, b.top, b.right - b.left, b.bottom - b.top).data; for (let i = 0; i < d.length; i += 4) worst = Math.min(worst, ratio([d[i], d[i + 1], d[i + 2]])); }
    return worst;
  },
  // The contrast of every text fully shown on the screen: what was measured, and what is too faint.
  legible(least = 4.5) {
    const view = document.getElementById("view"), port = view.getBoundingClientRect(), measured = [], faint = look.faded();
    for (const e of look.texts()) {
      const boxes = look.boxes(e), top = view.contains(e) ? port.top : 0, bottom = view.contains(e) ? port.bottom : innerHeight;
      if (!boxes.length || !boxes.every(b => b.top >= top - 0.5 && b.bottom <= bottom + 0.5)) continue;
      if (look.seen(e) < 0.99) continue;      // the night's words come and go
      const c = getComputedStyle(e), size = parseFloat(c.fontSize), large = size >= 24 || (size >= 18.66 && +c.fontWeight >= 700), got = look.contrast(e);
      measured.push(look.text(e));
      if (got < (large && !e.closest("#how") ? 3 : least)) faint.push(look.text(e).slice(0, 40) + ": " + got.toFixed(2));
    }
    return { measured, faint };
  },
  lines() { return [...document.getElementById("log").children].map(l => l.innerText.replace(/\s+/g, " ").trim()); },
  buttons() { return [...document.querySelectorAll("#acts button")].map(b => b.textContent); },
  press(label) { [...document.querySelectorAll("#acts button")].find(b => b.textContent === label).click(); },
};
"""

# Plays the session eight times faster, for the tests that look at its states rather than at its pace.
COMMANDS_SHOWN = "[...document.querySelectorAll('#commands code')].every(c => { const r = c.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; })"
FAST = "{ const real = setTimeout; window.setTimeout = (f, ms, ...rest) => real(f, ms / 8, ...rest); }\n"


class Case(unittest.TestCase):
    """One Chrome and one local server for the class, a fresh page for each test."""
    @classmethod
    def setUpClass(cls):
        cls.url, cls.stop = chrome.serve()
        cls.addClassCleanup(cls.stop)
        cls.browser = chrome.Browser()
        cls.addClassCleanup(cls.browser.close)

    def page(self, width=1440, height=900, where="", **options):
        page = self.browser.open(self.url + where, width=width, height=height, **options)
        self.addCleanup(page.close)
        page.js(LOOK + "; 1")
        return page

    def broken(self, page, style, check):
        """What a check says while a style breaks the page."""
        page.js(f"document.head.insertAdjacentHTML('beforeend', {'<style id=broken>' + style + '</style>'!r})")
        try:
            time.sleep(0.4)
            return check()
        finally:                                 # a check that fails must not leave the page broken for the next one
            page.js("document.getElementById('broken').remove()")

    def rest(self, page):
        """Wait until nothing glides any more: a scroll goes on after the gesture, or the press, that started it."""
        at = "[scrollY, document.getElementById('view').scrollTop]"
        before, now = None, page.js(at)
        while now != before:
            time.sleep(0.1)
            before, now = now, page.js(at)

    def push(self, page, place, by, done, look=lambda: None):
        """Scroll as a visitor does, with a finger on a touch screen and a wheel elsewhere, until something shows. A script's scroll would also work on a locked page."""
        finger = page.js("navigator.maxTouchPoints > 0")
        for _ in range(80):
            if page.js(done):
                return
            x, y = page.js(place)
            if not page.js(f"{y} > 0 && {y} < innerHeight"):
                break                            # the page itself moved instead
            if finger:
                page.finger(x, y, by)
            else:
                page.call("Input.synthesizeScrollGesture", x=x, y=y, yDistance=by, speed=3000, gestureSourceType="mouse")
            self.rest(page)
            look()
        self.fail(f"out of reach with a {'finger' if finger else 'wheel'}: {done}")

    def move(self, page, y):
        """Go there and wait for the picture and the ink. With reduced motion nothing glides or fades: two images are enough."""
        if page.js("matchMedia('(prefers-reduced-motion: reduce)').matches"):
            page.js(f"scrollTo({{top: {y}, behavior: 'instant'}}); new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        else:
            page.scroll(y)
            time.sleep(0.4)      # the ink takes a moment to turn from white to dark

    # Gestures start at the edge of the screen, not over the session: its transcript has a scroll of its own.
    def push_down(self, page, look=lambda: None, x="4"):
        self.push(page, f"[{x}, innerHeight * 0.75]", -0.6 * page.js("innerHeight"), "scrollY + innerHeight >= document.documentElement.scrollHeight - 2", look)

    def push_up(self, page, look=lambda: None):
        self.push(page, "[4, innerHeight * 0.25]", 0.6 * page.js("innerHeight"), "scrollY < 1", look)

    def picture(self, page):
        """What the screen shows: its sky, its moments, then its words with their place and colour, outside the session, which goes on by itself."""
        words = "look.words().filter(e => !e.closest('#window')).map(e => { const r = e.getBoundingClientRect(); return [e.textContent, r.left, r.top, getComputedStyle(e).color].join(); })"
        return page.js("look.tiles()"), page.js("look.moments()"), page.js(words)

    def apart(self, sky, other):
        """The largest difference between two skies. Not to the pixel: Chrome draws a canvas in one of two ways."""
        return max(abs(a - b) for a, b in zip(sky, other))

    def restart(self, page, again):
        """Play the session again: it starts from its first line. That line isn't alone for long at this pace, so note it when it comes."""
        page.js("window.again = []; new MutationObserver(() => window.again.push(look.lines())).observe(document.getElementById('log'), { childList: true })")
        again()
        page.until("window.again.some(lines => lines.length)")
        self.assertEqual(page.js("window.again.find(lines => lines.length)"), ["› Add rate limiting to the public API."])

    def pictures(self, page, style):
        """The screen as it is, then with a style that takes something away."""
        def picture():
            return page.call("Page.captureScreenshot", format="png")["data"]
        page.settle()
        return picture(), self.broken(page, style, picture)

    def ink(self, page):
        """How well the transcript's last line shows on the screen."""
        return page.js("look.ink({!r}, {!r})".format(*self.pictures(page, "#log > :last-child { color: transparent !important }")))

    def ring(self, page):
        """How well the ring around the focused element shows on the screen."""
        return page.js("look.ring({!r}, {!r})".format(*self.pictures(page, ":focus-visible { outline-color: transparent !important }")))

    def tap(self, page, label, button=None):
        """Press a button of the session, a copy button by its number, or any element, as a visitor does: a script's click would work on a button that nobody can press."""
        button = button or (f"document.querySelectorAll('[data-copy]')[{label}]" if isinstance(label, int) else f"[...document.querySelectorAll('#acts button')].find(b => b.textContent === {label!r})")
        self.rest(page)
        for _ in range(5):                       # what is left of a finger's last push can carry the page further
            page.js(button + ".scrollIntoView({block: 'nearest', behavior: 'instant'})")
            self.rest(page)
            x, y, inside = page.js(f"(() => {{ const r = {button}.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2, r.top >= 0 && r.bottom <= innerHeight]; }})()")
            if inside:
                break
        if page.js("navigator.maxTouchPoints > 0"):
            page.finger(x, y)
        else:
            page.call("Input.synthesizeTapGesture", x=x, y=y, gestureSourceType="mouse")

    def wait_for(self, page, label):
        page.until(f"look.buttons().includes({label!r})")

    def session(self, answer=None, width=1440, height=900, **options):
        """A page at the session, stopped at the question, or at the approval once `answer` is given."""
        page = self.page(width, height, where="#install", **options)
        self.wait_for(page, "Per API key")
        if answer:
            self.tap(page, answer)
            self.wait_for(page, "Approve")
        return page


class Night(Case):
    def follow(self, *size, **options):
        """Go through the six moments: each comes alone, in order, and the star stays where it was."""
        page, stars = self.page(*size, **options), []
        for i, time_ in enumerate(TIMES):
            page.scroll(page.js(f"look.middle({i})"))
            shown = [m for m in page.js("look.moments()") if m["seen"] > 0.01]
            self.assertEqual([m["time"] for m in shown], [time_], size)
            self.assertGreater(shown[0]["seen"], 0.99, (size, time_))
            stars.append(page.js("look.star()"))
            self.assertIsNotNone(stars[-1], f"no star at {time_}")
        # And nowhere else on the way: not at the top, between two moments, or in the morning.
        for place in ("0", "innerHeight * 0.25", *(f"look.middle({i}, {part})" for i in range(6) for part in (0.02, 0.25, 0.75, 0.98)), "document.getElementById('dawn').offsetTop"):
            page.scroll(page.js(place))
            stars.append(page.js("look.star()"))
            self.assertIsNotNone(stars[-1], f"no star at {place}")
        for star in stars:
            self.assertGreater(star["right"] - star["left"], 20)
            # The mark grows by an eighth after the approval, around the same point: its middle moves by less than 8 pixels.
            for low, high in (("left", "right"), ("top", "bottom")):
                self.assertAlmostEqual((star[low] + star[high]) / 2, (stars[0][low] + stars[0][high]) / 2, delta=8, msg=(size, star))

    def test_moments_come_in_order_and_the_star_stays(self):                                           # B1
        self.follow(1440, 900)

    def test_moments_come_in_order_on_a_dense_phone(self):                                             # B1
        self.follow(390, 844, density=2, touch=True)

    def journey(self, *size, **options):
        """Down to the end of the page and back up to the top, by gestures alone: the moments come in order, then in reverse."""
        page, met = self.page(*size, before=FAST, **options), []

        def look():
            page.settle()
            for m in page.js("look.moments()"):
                if m["seen"] > 0.5 and met[-1:] != [m["time"]]:
                    met.append(m["time"])

        self.push_down(page, look, "innerWidth / 2" if options.get("touch") else "4")      # a thumb goes to the middle, over the words
        self.assertEqual(met, TIMES)
        self.push_up(page, look)
        self.assertEqual(met, TIMES + TIMES[-2::-1])
        self.assertEqual(page.js("look.seen(document.querySelector('h1'))"), 1)

    def test_a_visitor_can_go_down_and_up_again(self):                                                 # B1, B2
        self.journey(1440, 900)

    def test_a_visitor_can_go_down_and_up_again_with_a_finger(self):                                   # B1, B2
        self.journey(390, 844, touch=True)

    def test_never_two_moments_at_once_on_the_way(self):                                               # B1
        page = self.page()
        for i in range(6):
            for part in (0.02, 0.1, 0.9, 0.98):
                page.scroll(page.js(f"look.middle({i}, {part})"))
                self.assertLessEqual(len([m for m in page.js("look.moments()") if m["seen"] > 0.01]), 1, (i, part))

    def test_scrolling_back_shows_the_same_picture(self):                                              # B2
        page = self.page(900, 600, density=2)
        def picture(y):
            page.scroll(y)
            time.sleep(0.5)      # the ink takes a moment to turn from white to dark, and back
            return self.picture(page)

        places = [0] + [page.js(f"look.middle({m}, {part})") for m, part in ((0, 0.6), (1, 0.4), (2, 0.93), (4, 0.5))]
        down = [picture(y) for y in places]
        for i, (sky, _, _) in enumerate(down):
            self.assertGreater(min(self.apart(sky, other) for other, _, _ in down[:i] + down[i + 1:]), 8, "the sky hardly changes: seeing it again would prove nothing")
        page.scroll(page.js("document.getElementById('dawn').offsetTop"))
        time.sleep(0.5)
        for y, (sky, moments, texts) in reversed(list(zip(places, down))):
            again = picture(y)
            self.assertEqual(again[1:], (moments, texts), y)
            self.assertLess(self.apart(again[0], sky), 4, y)       # not to the pixel: Chrome draws a canvas in one of two ways

    def test_the_light_goes_out_after_the_approval(self):                                              # B3
        for width, height in ((1440, 900), (390, 844), (320, 568), (844, 390)):      # the house and the land have their own place on each
            with self.subTest(width=width):
                self.light(width, height)

    def light(self, width, height):
        page = self.page(width, height, touch=width < 900)
        page.scroll(page.js("look.middle(1, 0.3)"))
        lamp = page.js("look.lamp()")
        self.assertIsNotNone(lamp, "the light is on while you read the intent")
        glow = f"look.glow({{left: {lamp['left']}, right: {lamp['right']}, top: {lamp['top']}, bottom: {lamp['bottom']}}})"
        self.assertGreater(page.js(glow), 60)
        page.scroll(page.js("look.middle(1)"))
        self.assertGreater(page.js(glow), 60, "it is on as long as you haven't scrolled past")
        for where in ("look.middle(2, 0.05)", "look.middle(2)", "look.middle(3)", "look.middle(4)", "look.middle(5)"):
            page.scroll(page.js(where))
            self.assertLess(page.js(glow), 6, f"the window still stands out from the wall at {where}")
        page.scroll(page.js("document.getElementById('dawn').offsetTop"))
        self.assertGreater(page.js(glow), 60, "the light is on again in the morning")

    def test_a_dragged_window_keeps_its_moment(self):                                                  # B10, edge case
        # A dragged window changes size many times. In a very short one, only its width counts: the opening's words wrap and the night starts elsewhere.
        for (width, height), (to_width, to_height) in (((1440, 900), (1000, 600)), ((1000, 600), (1440, 900)), ((844, 360), (320, 360)), ((320, 400), (844, 400))):
            for part in (0.3, 0.7):
                page = self.page(width, height, before=FAST)
                page.scroll(page.js(f"look.middle(3, {part})"))
                for step in range(1, 21):
                    page.resize(round(width + (to_width - width) * step / 20), round(height + (to_height - height) * step / 20))
                time.sleep(0.5)
                self.rest(page)
                page.settle()
                self.assertEqual([m["time"] for m in page.js("look.moments()") if m["seen"] > 0.99], [TIMES[3]], (width, height, to_width, to_height, part))
                self.assertEqual(page.js("look.faults()"), [])

    def test_a_turned_phone_keeps_its_moment(self):                                                    # B10, edge case
        page = self.page(390, 844, touch=True)
        page.scroll(page.js("look.middle(3)"))
        page.resize(844, 390, touch=True)
        time.sleep(1)
        page.settle()
        self.assertEqual([m["time"] for m in page.js("look.moments()") if m["seen"] > 0.99], [TIMES[3]])
        fresh = self.page(844, 390, touch=True)
        fresh.scroll(fresh.js("look.middle(3)"))
        self.assertIsNotNone(fresh.js("look.star()"))
        self.assertEqual(page.js("look.star()"), fresh.js("look.star()"))
        self.assertEqual(page.js("look.faults()"), [])


class Session(Case):
    def test_plays_to_the_question_and_waits(self):                                                    # B4
        page = self.page()
        self.assertEqual(page.js("look.lines()"), [], "nothing plays before the session is in view")
        page.scroll(page.js("document.getElementById('install').offsetTop"))
        self.wait_for(page, "Per API key")
        before = page.js("look.lines()")
        self.assertEqual(before[-2], "example-mapper looks for gaps in the draft: 1 open point")
        self.assertIn("per API key or per IP address?", before[-1])
        time.sleep(3)
        self.assertEqual(page.js("look.lines()"), before)
        self.assertEqual(page.js("look.buttons()"), ["Per API key", "Per IP address"])

    def test_jumping_to_it_finds_daylight_and_a_running_session(self):                                 # B4, edge case
        page = self.session()
        page.settle()
        self.assertGreater(min(page.js("look.tint(0, 0, 200, 60)")), 120, "the sky is still dark")

    def test_the_intent_follows_the_answer(self):                                                      # B5
        for answer, there, absent in (("Per API key", "key", "address"), ("Per IP address", "address", "key")):
            page = self.session(answer)
            card = page.js("document.getElementById('log').lastElementChild.innerText.toLowerCase()")
            self.assertEqual(card.count(there), 3, card)
            self.assertNotIn(absent, card)
            self.assertIn(f"› {answer}.", page.js("look.lines()"))

    def test_refused_as_often_as_you_try(self):                                                        # B6
        page = self.session("Per API key")
        start, files = len(page.js("look.lines()")), {"Edit app/limits.py", "Edit app/api.py", "Edit tests/test_rate.py"}
        for tries in range(1, 6):
            self.tap(page, "Let it code anyway")
            self.wait_for(page, "Approve")
            new = page.js("look.lines()")[start:]
            self.assertEqual(len(new), tries * 2)
            self.assertLessEqual(set(new[::2]), files)            # exactly an attempt, with nothing that says it worked
            self.assertEqual(set(new[1::2]), {REFUSED})
            self.assertNotIn("You approved this", page.js("document.getElementById('log').innerText"))
            self.assertEqual(page.js("look.buttons()"), ["Approve", "Let it code anyway"])
            self.assertEqual(page.js("[...document.querySelectorAll('#stages li')].map(s => s.dataset.state)"), ["done", "running"] + ["pending"] * 4)

    def finish(self, **options):
        page = self.session("Per API key", **options)
        self.assertNotIn("You approved this", page.js("document.getElementById('log').innerText"))
        self.tap(page, "Approve")
        self.wait_for(page, "Install it")
        time.sleep(0.8)
        text, at = page.js("look.lines().join('\\n')"), 0
        for part in ("You approved this", "Write app/limits.py", "Write tests/test_rate.py", "12 bugs planted, 11 caught, 1 missed",
                     "Haiku ACCEPT", "Sonnet REJECT", "Opus REJECT", "All done!", "Stop blocked", "Edit tests/test_rate.py",
                     "12 bugs planted, 12 caught", "Haiku, Sonnet, Opus ACCEPT", "intent-evaluator PASS", "EVERYTHING MATCHES THE INTENT."):
            self.assertIn(part, text[at:], options)
            at = text.index(part, at) + len(part)
        self.assertEqual(at, len(text), "nothing comes after the last line")
        self.assertTrue(page.js("(() => { const l = document.getElementById('log').lastElementChild.getBoundingClientRect(), v = document.getElementById('view')"
                                ".getBoundingClientRect(); return look.seen(document.getElementById('log').lastElementChild) === 1 && l.top >= Math.max(0, v.top) && l.bottom <= Math.min(innerHeight, v.bottom); })()"), f"the last line is hidden: {options}")
        self.assertGreaterEqual(self.ink(page), 4.5, f"the last line is covered or faded: {options}")

    def test_one_yes_plays_it_to_the_end(self):                                                        # B7
        self.finish()

    def test_one_yes_plays_it_to_the_end_on_a_phone(self):                                             # B7
        self.finish(width=390, height=844, touch=True, before=FAST)
        self.finish(width=844, height=390, touch=True, before=FAST)
        self.finish(width=360, height=640, touch=True, before=FAST)

    def test_every_line_can_be_read_when_it_comes(self):                                               # B7, B10
        for size in ((320, 568), (640, 360), (1440, 900)):
            page = self.session("Per API key", *size, reduced=True, before=FAST)      # no glide: a line is in place at once
            page.js("window.come = 0; window.missed = []; new MutationObserver(() => requestAnimationFrame(() => requestAnimationFrame(() => { come++; const line = document.getElementById('log').lastElementChild; if (look.unread()) missed.push(look.unread()); if (look.seen(line) < 1) missed.push('not visible: ' + look.text(line)); })))"
                    ".observe(document.getElementById('log'), { childList: true })")
            self.tap(page, "Approve")
            self.wait_for(page, "Install it")
            self.assertGreater(page.js("come"), 12)
            self.assertEqual(page.js("missed"), [], size)

    def test_a_covered_line_is_found(self):                                                            # B7: the check of the last line can fail
        page = self.session()
        time.sleep(0.8)
        self.assertGreaterEqual(self.ink(page), 4.5)
        for style in ("#view { mask-image: linear-gradient(#0004, #0004) }", "#window { position: relative } #window::after { content: ''; position: absolute; inset: 0; background: rgb(20 26 39 / 0.8) }"):
            self.assertLess(self.broken(page, style, lambda: self.ink(page)), 4.5, style)

    def test_what_a_finished_session_offers(self):                                                     # B8, and scrolling away meanwhile
        page = self.session("Per API key", width=390, height=844, touch=True, before=FAST)
        self.tap(page, "Approve")
        page.scroll(0)
        there = page.js("look.lines().length")
        self.wait_for(page, "Install it")                     # it carries on to its end while the visitor looks elsewhere, and leaves them there
        self.assertGreater(page.js("look.lines().length"), there)
        self.assertEqual(page.js("scrollY"), 0)
        page.scroll(page.js("document.getElementById('install').offsetTop"))
        self.assertFalse(page.js(COMMANDS_SHOWN), "they are on the screen already, so nothing below is proven")
        self.tap(page, "Install it")
        page.until(COMMANDS_SHOWN, 5)
        self.assertEqual(page.js("document.activeElement.dataset.copy"), "command-1")
        self.push_up(page)                                    # the visitor can leave, and come back
        self.restart(page, lambda: self.tap(page, "Play again"))
        self.wait_for(page, "Per API key")
        self.push_up(page)

    # Notes each change of the row of stages, with the transcript's last line at that moment.
    WATCH = """addEventListener("DOMContentLoaded", () => { window.trail = []; const row = document.getElementById("stages");
      new MutationObserver(() => { const now = [...row.children].map(s => s.dataset.state[0]).join(""), last = document.getElementById("log").lastElementChild;
        if (!trail.length || trail[trail.length - 1][0] !== now) trail.push([now, last ? last.innerText : ""]); }).observe(row, { subtree: true, attributes: true, attributeFilter: ["data-state"] }); });\n"""

    def test_the_row_of_stages_follows_the_work(self):                                                 # B20
        for width, height in ((1440, 900), (390, 844), (640, 360)):
            with self.subTest(width=width):
                self.stages(width, height)

    def stages(self, width, height):
        page = self.session(width=width, height=height, before=FAST + self.WATCH)
        row = "[...document.querySelectorAll('#stages li')].map(s => [s.textContent, getComputedStyle(s, '::before').content.replace(/\"/g, ''), s.getAttribute('aria-current'), look.seen(s)])"
        rest = [[name, "○", None, 1] for name in ("Approval", "Tests", "Mutants", "Reviews", "Evaluator")]
        self.assertEqual(page.js(row), [["Gaps", "●", "step", 1]] + rest, "at the question")
        self.assertLessEqual(page.js("document.getElementById('stages').getBoundingClientRect().bottom"), page.js("document.getElementById('view').getBoundingClientRect().top") + 0.5)
        self.tap(page, "Per API key")
        self.wait_for(page, "Approve")
        self.assertEqual(page.js(row)[:2], [["Gaps", "✓", None, 1], ["Approval", "●", "step", 1]], "at the approval")
        self.tap(page, "Approve")
        self.wait_for(page, "Install it")
        trail = page.js("trail")
        # d: done, r: running, p: still to come. The reviewers' refusal sends the work back to the tests.
        self.assertEqual([state for state, _ in trail], ["pppppp", "rppppp", "drpppp", "ddrppp", "dddrpp", "ddddrp", "ddrppp", "dddrpp", "ddddrp", "dddddr", "dddddd"])
        # Each stage is lit by the line that starts it: a wrong stage would be worse than none.
        for (state, line), start in zip(trail, ["› Add rate limiting", "Drafting the behaviours", "› Per API key.", "Intent: rate limiting", "Write tests/test_rate.py", "12 bugs planted, 11 caught",
                                                "Stop blocked", "Edit tests/test_rate.py", "Mutation testing app/limits.py: 12 bugs", "Haiku, Sonnet, Opus", "EVERYTHING MATCHES"]):
            self.assertTrue(line.startswith(start), (state, line, start))
        self.assertEqual([(mark, current) for _, mark, current, _ in page.js(row)], [("✓", None)] * 6)
        page.js("trail.length = 0")
        self.tap(page, "Play again")
        self.wait_for(page, "Per API key")
        self.assertEqual([state for state, _ in page.js("trail")], ["pppppp", "rppppp"], "the row starts over with the session")


class Install(Case):
    # The clipboard is replaced by a stand-in, so the tests never touch the one of the person running them.
    KEEP = "Object.defineProperty(navigator, 'clipboard', {value: {writeText: t => { window.copied = t; return Promise.resolve(); }}})"
    REFUSE = "Object.defineProperty(navigator, 'clipboard', {value: {writeText: () => Promise.reject(new Error('refused'))}})"

    def test_each_button_copies_its_own_command(self):                                                 # B9
        for options in ({}, {"width": 390, "height": 844, "touch": True}):
            page = self.page(where="#install", before=self.KEEP, **options)
            self.assertEqual(page.js("document.querySelectorAll('[data-copy]').length"), 2)
            for i, command in enumerate(COMMANDS):
                self.tap(page, i)
                page.until(f"document.querySelectorAll('[data-copy]')[{i}].textContent === 'Copied'")
                self.assertEqual(page.js("window.copied"), command)

    def test_a_refused_clipboard_selects_the_command(self):                                            # B9
        page = self.page(where="#install", before=self.REFUSE)
        for i, command in enumerate(COMMANDS):
            self.tap(page, i)
            page.until(f"document.querySelectorAll('[data-copy]')[{i}].textContent === 'Copy by hand'")
            self.assertEqual(page.js("getSelection().toString()"), command)

    def test_everything_comes_from_the_site_and_stays_light(self):                                     # B16
        page = self.page(before=FAST)
        for y in page.js("[...look.stops(), ...look.ending()]"):      # anything loaded on the way counts too
            page.scroll(y)
        self.wait_for(page, "Per API key")
        asked = [e["request"]["url"] for e in page.seen("Network.requestWillBeSent")]
        self.assertGreater(len(asked), 4)
        self.assertEqual([u for u in asked if not u.startswith(self.url)], [])
        weight = sum(e["encodedDataLength"] for e in page.seen("Network.loadingFinished"))
        self.assertGreater(weight, 100_000)
        self.assertLessEqual(weight, 500 * 1024)

    def test_the_project_and_how_it_works_are_one_link_away(self):                                     # B18, how B5
        for width, height in ((320, 568), (600, 800), (844, 390), (1440, 900)):
            page = self.page(width, height)
            self.assertTrue(page.js(f"[...document.querySelectorAll('header a')].some(a => a.href === {REPOSITORY!r} && look.seen(a) === 1)"), width)
            how = "[...document.links].filter(a => a.textContent === 'How it works' && look.seen(a) === 1)"
            self.assertEqual(page.js(how + ".length"), 1, width)
            self.tap(page, "How it works", how + "[0]")
            How.at_the_top(self, page, (width, height))

    def test_a_turned_phone_stays_on_the_install_screen(self):                                         # docs B13
        self.turned((390, 844), (320, 568), (412, 915))

    def test_a_phone_held_sideways_or_a_tablet_stays_on_the_install_screen(self):                      # docs B13
        self.turned((768, 1024), (844, 390), (568, 320))

    def test_a_turned_iphone_stays_on_the_install_screen(self):                                        # docs B13: Safari's own bars leave less room, held sideways, than the commands take
        self.turned((402, 714), other=(874, 290))

    def turned(self, *sizes, other=None):
        # How much of itself each of the session and the commands shows, or how much of the window it fills when it is taller, and whether what a visitor uses there is whole on the screen.
        shown = """(() => { const part = id => { const r = document.getElementById(id).getBoundingClientRect(); return Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0)) / Math.min(r.height, innerHeight); };
          const c = document.getElementById("command-1").getBoundingClientRect(); return { session: part("window"), commands: part("commands"), copy: c.top >= 0 && c.bottom <= innerHeight, top: document.getElementById("install").getBoundingClientRect().top, end: document.getElementById("how").getBoundingClientRect().top }; })()"""
        for size in sizes:
            for looked, place in (("session", "document.getElementById('install').offsetTop"), ("session", "Math.min(document.getElementById('window').getBoundingClientRect().top + scrollY - 40, document.getElementById('how').offsetTop - innerHeight)"), ("commands", "document.getElementById('how').offsetTop - innerHeight"),
                                  ("commands", "document.getElementById('commands').getBoundingClientRect().top + scrollY - 140")):           # as "Try it" leaves it at the end of the page
                if size[0] > size[1] and "- 140" in place:
                    continue                     # held sideways, the session is beside the commands there, and shows more of itself
                page = self.page(*size, before=FAST)
                page.js("document.head.insertAdjacentHTML('beforeend', '<style>* { overflow-anchor: none !important }</style>')")
                page.scroll(page.js(place))
                first, before = page.js(shown), page.js("scrollY - document.getElementById('install').offsetTop")
                for turned in (other or size[::-1], size):
                    page.resize(*turned)
                    time.sleep(0.5)
                    self.rest(page)
                    page.settle()
                    now = page.js(shown)
                    where = (size, looked, place, turned, first, now)
                    self.assertLessEqual(now["top"], 1, (where, "it went back into the night"))
                    self.assertGreaterEqual(now["end"], min(turned[1], first["end"]) - 4, (where, "it went on to the next section"))
                    self.assertGreater(now[looked], min(0.6, first[looked] - 0.05), (where, "what was looked at is gone"))
                    if looked == "commands" and first["copy"]:
                        self.assertTrue(now["copy"], (where, "the first command left the screen"))
                    self.assertGreater(page.js("look.light(look.tint(0, 0, innerWidth, innerHeight))"), 0.3, (where, "it isn't day"))
                    self.assertEqual(page.js("look.faults().filter(f => !f.startsWith('the newest line'))"), [], where)
                self.assertAlmostEqual(page.js("scrollY - document.getElementById('install').offsetTop"), before, delta=2, msg=(size, looked, place, "turned back, it shows another place"))
                self.doCleanups()


class How(Case):
    """The section on how it works. Sizes, Everyone and Contrast read its words too, as they read the whole page."""
    TITLES = ["The intent lives outside the conversation.", "You define done. A script checks it."]
    POINTS = [["A session starts, resumes or is compacted", "The intent is read back into Claude’s context."],
              ["You send a message", "Claude is reminded to update the intent first if you change the task."],
              ["Claude edits code", "Its edit tools are refused until you approve the intent."],
              ["Claude tries to finish", "The checks run. If something is missing, Claude goes back to work. If it is stuck, it asks you."]]
    LINKS = ["How it works", "How we measured", "Try it", "GitHub"]
    # The smallest windows, phones both ways, tablets, both sides of each change of layout, and the largest screen.
    EVERY = ((320, 360), (320, 568), (390, 844), (600, 360), (719, 561), (720, 561), (768, 1024), (844, 390), (1024, 768), (1239, 700), (1241, 700), (1280, 560), (1440, 900), (2560, 600), (2560, 1440))
    RING = "getComputedStyle(document.querySelector('.points')).display === 'grid'"

    def at_the_top(self, page, size):
        """After a link to the section: its title is at the top of the window, whole, in daylight, and nothing is wrong around it."""
        time.sleep(0.3)
        self.rest(page)
        page.settle()
        top, start, end = page.js("(() => { const r = document.querySelector('#how h2').getBoundingClientRect(); return [document.getElementById('how').getBoundingClientRect().top, r.top, r.bottom]; })()")
        self.assertAlmostEqual(top, 0, delta=1, msg=(size, "the section doesn't start at the top"))
        self.assertGreaterEqual(start, 0, size)
        self.assertLessEqual(start, max(76, page.js("innerHeight") * 0.15), (size, "the title is far from the top"))
        self.assertLessEqual(end, page.js("innerHeight"), size)
        self.assertEqual(page.js("look.seen(document.querySelector('#how h2'))"), 1, size)
        self.assertGreater(page.js("look.light(look.tint(0, 0, innerWidth, innerHeight))"), 0.5, (size, "it isn't day"))
        self.assertEqual(page.js("look.faults()"), [], size)

    def test_every_link_leads_to_its_title(self):                                                      # how B5
        for size in ((320, 360), (390, 844), (844, 390), (1280, 560), (1440, 900), (2560, 1440), (390, 2600), (960, 2060), (1080, 2400)):      # the last three are taller than the section's words
            page = self.page(*size, touch=size[0] < 900, before=FAST)
            for i in page.js("[...document.links].flatMap((a, i) => a.textContent === 'How it works' && a.getClientRects().length ? [i] : [])"):
                page.scroll(0 if page.js(f"!document.links[{i}].closest('#install')") else page.js("document.getElementById('commands').getBoundingClientRect().top + scrollY - 100"))
                self.tap(page, "How it works", f"document.links[{i}]")
                self.at_the_top(page, (*size, i))
        self.assertEqual(page.js("[...document.links].filter(a => a.textContent === 'How it works').every(a => a.hash === '#how')"), True)

    # The darkest colour of the sky behind the section's words that are on the screen, whole or not: 0.47 at the zenith of a day, 0.3 on the far hills.
    BEHIND = """Math.min(1, ...look.texts().filter(e => e.closest("#how")).flatMap(look.boxes).map(b => ({ ...b, top: Math.max(0, b.top), bottom: Math.min(innerHeight, b.bottom) })).filter(b => b.bottom > b.top)
      .flatMap(b => { const d = look.sky(b.left, b.top, b.right - b.left, b.bottom - b.top).data, out = []; for (let i = 0; i < d.length; i += 28) out.push(look.light([d[i], d[i + 1], d[i + 2]])); return Math.min(...out.slice(0, 60000)); }))"""

    def daylight(self, *sizes, **options):
        for size in sizes:
            page = self.page(*size, before=FAST, **options)
            install, how, end = page.js("[document.getElementById('install').offsetTop, document.getElementById('how').offsetTop, document.documentElement.scrollHeight - innerHeight]")
            page.scroll(install)
            day, stands = page.js("look.tint(0, 0, innerWidth, 30)"), page.js("look.lamp() !== null")
            # The land stands on the install screen when that screen fits the window, as before this section came.
            self.assertEqual(stands, page.js("document.getElementById('install').offsetHeight <= innerHeight + 2"), size)
            enters, title = how - size[1], page.js("document.querySelector('#how h2').getBoundingClientRect().top + scrollY") - size[1]
            # Closer looks as the title comes over the edge of the screen, where the land would be if it were late.
            for y in [*sorted([*(enters + size[1] * part / 16 for part in range(1, 16)), *(title + part * 12 for part in range(1, 7))]), *(how + (end - how) * part / 6 for part in range(7))]:
                page.scroll(y)
                self.assertGreater(page.js(self.BEHIND), 0.4, (size, y - how, "something dark is behind the words"))
                for now, then in zip(page.js("look.tint(0, 0, innerWidth, 30)"), day):
                    self.assertAlmostEqual(now, then, delta=2, msg=(size, y - how, "the daylight changes"))
            self.assertIsNone(page.js("look.lamp()"), (size, "the house is still there at the end"))
            self.doCleanups()

    def test_the_land_sinks_before_the_words_come_on_a_laptop(self):                                   # how B1
        self.daylight((901, 900), (1440, 900))

    def test_the_land_sinks_before_the_words_come_on_a_large_screen(self):                             # how B1
        self.daylight((1280, 1000), (2560, 1440))

    def test_the_land_sinks_before_the_words_come_on_a_phone(self):                                    # how B1
        self.daylight((320, 360), (390, 844), (844, 390))

    def test_the_land_is_gone_before_the_words_come_with_reduced_motion(self):                         # how B1, B7
        self.daylight((390, 844), (1440, 900), (2560, 1440), reduced=True)

    def test_arriving_straight_on_it_finds_daylight(self):                                             # how B1, B5: a link shared to the section itself
        for size in ((320, 360), (390, 844), (844, 390), (1440, 900), (2560, 1440)):
            for reduced in (False, True):
                page = self.page(*size, where="#how", touch=size[0] < 900, before=FAST, reduced=reduced)
                self.at_the_top(page, (*size, reduced))
                self.assertGreater(page.js(self.BEHIND), 0.4, (size, reduced, "something dark is behind the words"))
                self.assertEqual([m for m in page.js("look.moments()") if m["seen"] and page.js("document.getElementById('stage').getBoundingClientRect().bottom > 0")], [], (size, reduced, "the night is on the screen"))

    def test_a_house_behind_the_words_is_found(self):                                                  # how B1: the check above can fail
        page = self.page(1440, 900, where="#install", before=FAST)
        page.settle()
        self.assertGreater(page.js(self.BEHIND), 0.4)
        # The same words, brought up over the land while it still stands.
        self.assertLess(self.broken(page, "#how { transform: translateY(-220px) }", lambda: page.js(self.BEHIND)), 0.4)

    # The page as it was published just before this section came. The comparison below only proves that the section left the install screen alone:
    # take it away, with the line that fetches this commit in check.yml, the day that screen changes on purpose.
    BEFORE = "2744965007c15722c63cb10d3dca18b90e58893e"

    # The largest difference between two pictures of the screen, each square of 20 pixels being one average colour.
    APART = """(async (...pair) => { const [a, b] = await Promise.all(pair.map(async data => { const i = new Image(); i.src = "data:image/png;base64," + data; await i.decode(); const c = new OffscreenCanvas(i.width, i.height).getContext("2d"), out = []; c.drawImage(i, 0, 0);
      for (let y = 0; y + 20 <= i.height; y += 20) for (let x = 0; x + 20 <= i.width; x += 20) { const d = c.getImageData(x, y, 20, 20).data; for (let k = 0; k < 3; k++) { let sum = 0; for (let n = k; n < d.length; n += 4) sum += d[n]; out.push(sum / 400); } } return out; }));
      return a.length === b.length ? Math.max(...a.map((v, i) => Math.abs(v - b[i]))) : 255; })"""

    def test_the_install_screen_looks_as_before(self):                                                 # how B1
        # In three of these windows, 1194 to 1240 high, the screen just fits: a few pixels more, and its land would go away.
        self.as_before(((320, 568), (390, 844), (844, 390), (390, 1240), (768, 1200), (834, 1194), (901, 900), (1440, 700), (1440, 900), (1920, 1080)), reduced=True)

    def test_the_install_screen_looks_as_before_with_motion(self):                                     # how B1
        self.as_before(((390, 844), (768, 1200), (901, 900), (1440, 900)), reduced=False)

    def as_before(self, sizes, reduced):
        with tempfile.TemporaryDirectory(prefix="lodestar-before-") as folder:
            old = subprocess.run(["git", "archive", self.BEFORE, "docs"], cwd=chrome.DOCS.parent, capture_output=True)
            self.assertEqual(old.returncode, 0, f"the page as it was is needed: git fetch --depth=1 origin {self.BEFORE}")
            with tarfile.open(fileobj=io.BytesIO(old.stdout)) as archive:
                archive.extractall(folder)
            url, stop = chrome.serve(pathlib.Path(folder, "docs"))
            self.addClassCleanup(stop)
            stands = set()
            top, box = "document.getElementById('install').offsetTop", "(() => { const r = document.getElementById('window').getBoundingClientRect(); return [r.left, r.top, r.width, r.height].join(); })()"

            def look(page, end):
                """The install screen from its top, then from its end as far as the page went before: where its session is, and a picture. The session plays by itself,
                so only its place counts, and the new link is left out."""
                page.js("document.head.insertAdjacentHTML('beforeend', '<style id=extra>#window > *, #install a[href=\"#how\"] { visibility: hidden !important }</style>')")
                seen = []
                for place in (0, end):
                    self.move(page, page.js(top) + place)
                    time.sleep(0.2)
                    seen.append((page.js(box), page.call("Page.captureScreenshot", format="png")["data"]))
                page.js("document.getElementById('extra').remove()")
                return seen

            for size in sizes:
                # One page after the other: on Linux, Chrome doesn't draw a page while another one is in front of it.
                before = self.browser.open(url, width=size[0], height=size[1], before=FAST, reduced=reduced)
                end = before.js("document.getElementById('install').offsetHeight") - size[1]
                old = look(before, end)
                before.close()
                page = self.page(*size, before=FAST, reduced=reduced)
                for place, (was, old_picture), (now, picture) in zip(("its top", "its end"), old, look(page, end)):
                    self.assertEqual(now, was, (size, reduced, place, "the session moved"))
                    self.assertLess(page.js(f"{self.APART}({picture!r}, {old_picture!r})"), 3, (size, reduced, place, "it doesn't look as before"))
                for place in (0, end):
                    self.move(page, page.js(top) + place)
                    self.assertEqual(page.js("look.legible().faint"), [], (size, reduced, place, "the new link is lost on the land"))
                    if page.js("look.lamp() !== null"):
                        stands.add(size)
                self.doCleanups()
            self.assertEqual(stands, {size for size in sizes if size[1] >= 900}, "the house wasn't compared where it stands")

    def test_the_new_link_leaves_the_install_screen_alone(self):                                       # how B1
        places = """look.texts().filter(e => e.closest("#install") && !e.closest("#window") && look.text(e) !== "How it works").map(e => { const r = e.getBoundingClientRect(); return [look.text(e), r.left, r.top].join(); })"""
        for size in ((844, 390), (901, 900), (1440, 900), (1920, 1080)):
            page = self.page(*size, before=FAST)
            page.scroll(page.js("document.getElementById('dawn').offsetTop"))
            lamp = page.js("look.lamp()")
            page.scroll(page.js("document.getElementById('install').offsetTop"))
            if page.js("document.getElementById('install').offsetHeight <= innerHeight + 2"):
                self.assertEqual(page.js("look.lamp()"), lamp, (size, "the house has begun to sink"))
            with_it = page.js(places), page.js("document.getElementById('install').offsetHeight <= innerHeight + 2")
            self.assertGreater(len(with_it[0]), 5)
            without = self.broken(page, "#commands > :last-child { display: none }", lambda: (page.js(places), page.js("document.getElementById('install').offsetHeight <= innerHeight + 2")))
            self.assertEqual(with_it, tuple(without), (size, "the link moves the screen's words, or makes it too tall for its land"))

    def test_a_turned_phone_stays_on_the_section(self):                                                # how B1
        # The section's words on the screen: the numbers of the first and of the last one, in page order.
        reading = """(() => { const on = look.texts().filter(e => e.closest("#how")).flatMap((e, i) => { const r = e.getBoundingClientRect(); return r.bottom > 0 && r.top < innerHeight ? [i] : []; }); return [Math.min(...on), Math.max(...on)]; })()"""
        # How far into the section the top of the screen is. At the end of the page, a taller screen can't start as low: then its end is on the screen.
        place = "(() => { const how = document.getElementById('how'), end = document.documentElement.scrollHeight - innerHeight; return [(scrollY - how.offsetTop) / how.offsetHeight, (end - how.offsetTop) / how.offsetHeight]; })()"
        for size in ((390, 844), (320, 568), (768, 1024)):
            for part in (0, 0.3, 0.6, 1):
                # Chrome keeps the words in place by itself, with a touch screen when it turns, and elsewhere by anchoring the scroll. Not every browser does.
                page = self.page(*size, before=FAST)
                page.js("document.head.insertAdjacentHTML('beforeend', '<style>* { overflow-anchor: none !important }</style>')")
                page.scroll(page.js(f"(() => {{ const how = document.getElementById('how').offsetTop; return how + (document.documentElement.scrollHeight - innerHeight - how) * {part}; }})()"))
                first, last = page.js(reading)
                there = page.js(place)
                for turned in (size[::-1], size):
                    page.resize(*turned)
                    time.sleep(0.5)
                    self.rest(page)
                    page.settle()
                    self.assertLessEqual(page.js("document.getElementById('how').getBoundingClientRect().top"), turned[1] / 2, (size, part, turned, "it left the section"))
                    now = page.js(reading)
                    self.assertTrue(now[0] <= last and first <= now[1], (size, part, turned, "nothing of what was read is still on the screen", [first, last], now))
                    is_at, lowest = page.js(place)
                    self.assertAlmostEqual(is_at, min(there[0], lowest), delta=0.01, msg=(size, part, turned, "it isn't as far into the section"))
                    self.assertGreater(page.js("look.light(look.tint(0, 0, innerWidth, innerHeight))"), 0.5, (size, part, turned))
                    self.assertEqual(page.js("look.faults()"), [], (size, part, turned))

    # The star's middle and the ring's radius, the four dots, then each point's words: their box, and how close it comes to the star.
    ROUND = """(() => { const svg = document.querySelector("#how svg"), s = svg.getBoundingClientRect(), x = (s.left + s.right) / 2, y = (s.top + s.bottom) / 2, k = s.width / 760, middle = r => [(r.left + r.right) / 2 - x, (r.top + r.bottom) / 2 - y];
      const star = svg.querySelector("use").getBoundingClientRect(), dots = [...svg.querySelectorAll("circle")].filter(c => c.getClientRects().length && c.getBoundingClientRect().width).map(c => middle(c.getBoundingClientRect()));
      const points = [...document.querySelectorAll(".points > li")].map(li => { const all = [...li.children].flatMap(look.boxes), b = { left: Math.min(...all.map(r => r.left)) - x, right: Math.max(...all.map(r => r.right)) - x, top: Math.min(...all.map(r => r.top)) - y, bottom: Math.max(...all.map(r => r.bottom)) - y };
        return { words: [...li.children].map(look.text), ...b, near: Math.hypot(Math.max(b.left, -b.right, 0), Math.max(b.top, -b.bottom, 0)) }; });
      const arcs = [...svg.querySelectorAll('path[stroke^="url(#q"]')].filter(a => a.getClientRects().length && a.getBoundingClientRect().width).length;
      return { ring: 140 * k, dot: 6.5 * k, dots, arcs, points, star: { left: star.left - x, right: star.right - x, top: star.top - y, bottom: star.bottom - y } }; })()"""

    def around(self, page, size):
        """The four points stand around the star, clockwise from the top, each by its dot on the ring, and nothing touches."""
        seen = page.js(self.ROUND)
        self.assertEqual([p["words"] for p in seen["points"]], self.POINTS, size)
        self.assertEqual((len(seen["dots"]), seen["arcs"]), (4, 4), size)
        for (dx, dy), p, dot in zip(((0, -1), (1, 0), (0, 1), (-1, 0)), seen["points"], sorted(seen["dots"], key=lambda d: ((0, -1), (1, 0), (0, 1), (-1, 0)).index((round(d[0] / seen["ring"]), round(d[1] / seen["ring"]))))):
            self.assertAlmostEqual(dot[0], dx * seen["ring"], delta=1.5, msg=size)
            self.assertAlmostEqual(dot[1], dy * seen["ring"], delta=1.5, msg=size)
            x, y = (p["left"] + p["right"]) / 2, (p["top"] + p["bottom"]) / 2
            self.assertGreater(x * dx + y * dy, seen["ring"], (size, p["words"], "not on its side"))
            self.assertLess(abs(x * dy + y * dx), 20, (size, p["words"], "not facing its dot"))
            self.assertGreater(p["near"], seen["ring"] + seen["dot"] + 4, (size, p["words"], "touches the ring"))
            self.assertLess(p["near"], seen["ring"] + 60, (size, p["words"], "far from its dot"))
        for i, p in enumerate(seen["points"]):
            for q in seen["points"][i + 1:]:
                self.assertTrue(p["right"] + 8 < q["left"] or q["right"] + 8 < p["left"] or p["bottom"] + 8 < q["top"] or q["bottom"] + 8 < p["top"], (size, p["words"], q["words"], "touch"))
        for side in ("left", "right", "top", "bottom"):
            self.assertLess(abs(seen["star"][side]), seen["ring"], (size, "the star leaves its ring"))

    def listed(self, page, size):
        """The four points come one under the other, all under the star, and the ring isn't there without its words."""
        seen = page.js(self.ROUND)
        self.assertEqual([p["words"] for p in seen["points"]], self.POINTS, size)
        self.assertEqual(seen["dots"], [], size)
        self.assertEqual(seen["arcs"], 0, (size, "the ring's arcs are there without its words"))
        floor = seen["star"]["bottom"]
        for p in seen["points"]:
            self.assertGreater(p["top"], floor, (size, p["words"]))
            self.assertAlmostEqual(p["left"], seen["points"][0]["left"], delta=2, msg=(size, p["words"]))
            floor = p["bottom"]

    def test_the_four_points_in_order_at_every_size(self):                                             # how B2
        ring = []
        for size in self.EVERY:
            page = self.page(*size, where="#how", before=FAST)
            (self.around if page.js(self.RING) else self.listed)(page, size)
            ring += [size] if page.js(self.RING) else []
        # The ring is there wherever it fits: from 720 pixels wide, unless the window is very low.
        self.assertEqual(ring, [size for size in self.EVERY if size[0] >= 720 and size[1] > 560])

    def test_a_ring_that_is_too_tight_is_found(self):                                                  # how B2: the check above can fail
        page = self.page(1440, 900, where="#how", before=FAST)
        self.around(page, "as it is")
        for style in (".points { gap: 0 !important }", ".points li:nth-child(2) { translate: -60px }", ".points li:nth-child(4) { translate: 0 90px }", "#how svg { translate: 30px !important }",
                      ".points li:nth-child(1) { grid-area: 3 / 1 / 4 / -1 !important } .points li:nth-child(3) { grid-area: 1 / 1 / 2 / -1 !important }", "#how circle { display: none }"):
            with self.assertRaises((AssertionError, ValueError), msg=style):
                self.broken(page, style, lambda: self.around(page, style))

    def test_the_star_shines_and_stays_while_the_sky_turns(self):                                      # how B2
        orange = """(async data => { const i = new Image(); i.src = "data:image/png;base64," + data; await i.decode(); const c = new OffscreenCanvas(i.width, i.height).getContext("2d"); c.drawImage(i, 0, 0);
          const s = document.querySelector("#how use").getBoundingClientRect(), d = c.getImageData(s.left, s.top, s.width, s.height).data; let n = 0; for (let k = 0; k < d.length; k += 4) n += d[k] > 235 && d[k + 1] > 75 && d[k + 1] < 190 && d[k + 2] < 90; return n / (s.width * s.height); })"""
        turn, star = "document.getElementById('trails').getAttribute('transform')", "(() => { const r = document.querySelector('#how use').getBoundingClientRect(); return [r.left, r.top + scrollY]; })()"
        for size, reduced, scripts in (((390, 844), False, True), ((1440, 900), False, True), ((1440, 900), True, True), ((390, 844), True, False), ((1440, 900), True, False)):
            page = self.page(*size, where="#how", before=FAST, reduced=reduced, scripts=scripts)      # without the script, nothing turns either
            page.settle()
            painted = page.js(f"{orange}({page.call('Page.captureScreenshot', format='png')['data']!r})")
            self.assertGreater(painted, 0.12, (size, scripts, "no star"))       # its box is mostly sky: the logo is two thin blades
            self.assertGreater(page.js("{}({!r}, {!r})".format(self.APART, *self.pictures(page, "#trails { visibility: hidden }"))), 5, (size, scripts, "no trails"))
            before, there = page.js(turn), page.js(star)
            page.scroll(page.js("scrollY + 150"))
            self.assertEqual(page.js(turn) == before, reduced, (size, reduced, "the trails turn with the scroll, and not with reduced motion"))
            for now, then in zip(page.js(star), there):
                self.assertAlmostEqual(now, then, delta=0.5)

    def test_the_end_leads_back_to_the_commands_and_to_the_repository(self):                           # how B6
        for size in ((320, 360), (320, 568), (390, 844), (844, 390), (1440, 900), (2560, 1440)):
            page = self.page(*size, touch=size[0] < 900, before=FAST)
            page.scroll(page.js("document.documentElement.scrollHeight"))
            page.js("addEventListener('click', e => { const a = e.target.closest('a'); window.went = a && a.href; if (a && a.origin !== location.origin) e.preventDefault(); }, true)")
            link = "[...document.querySelectorAll('#how a')].find(a => a.textContent === {!r})"
            self.tap(page, "GitHub", link.format("GitHub"))
            page.until("window.went", 5)
            self.assertEqual(page.js("window.went"), REPOSITORY, size)
            self.tap(page, "Try it", link.format("Try it"))
            page.until("window.went !== %r" % REPOSITORY, 5)
            self.rest(page)
            page.settle()
            self.assertTrue(page.js("(() => { const c = document.getElementById('command-1'), r = c.getBoundingClientRect(); return look.seen(c) === 1 && r.top >= 0 && r.bottom <= innerHeight && c.contains(document.elementFromPoint((r.left + r.right) / 2, (r.top + r.bottom) / 2)); })()"),
                            (size, "the first command isn't on the screen"))

    def test_its_links_work_without_the_script(self):                                                  # how B7
        for size in ((390, 844), (1440, 900)):
            page = self.page(*size, scripts=False)
            for link, target in ((0, "how"), (-2, "commands")):        # the first "How it works" on the screen, and "Try it" at the end
                button = f"[...document.links].filter(a => ['How it works', 'Try it'].includes(a.textContent) && a.getClientRects().length && (a.hash === '#{target}')).at({link if target == 'how' else 0})"
                self.tap(page, target, button)
                self.rest(page)
                self.assertTrue(page.js(f"(() => {{ const r = document.querySelector('#{target} h2, #{target} h3').getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight; }})()"), (size, target))
            self.assertTrue(page.js("(() => { const r = document.getElementById('command-1').getBoundingClientRect(); return look.seen(document.getElementById('command-1')) === 1 && r.top >= 0 && r.bottom <= innerHeight; })()"), (size, "after \"Try it\", the first command isn't on the screen"))
            (self.around if page.js(self.RING) else self.listed)(page, size)

    # Every line of the section's words that is whole on the screen, from three pictures: the screen, the screen without its words, and its words alone. Behind a line there
    # may be the sky, a button or the drawing of the star: its colour must stand out from each pixel there. In front of it there must be nothing: its strokes must all be seen.
    LINES = """(async (...all) => { const [shown, bare, alone] = await Promise.all(all.map(async data => { const i = new Image(); i.src = "data:image/png;base64," + data; await i.decode(); const c = new OffscreenCanvas(i.width, i.height).getContext("2d"); c.drawImage(i, 0, 0); return c.getImageData(0, 0, i.width, i.height); }));
      const k = shown.width / innerWidth, known = new Map(), light = (p, i) => { const key = p.data[i] << 16 | p.data[i + 1] << 8 | p.data[i + 2]; if (!known.has(key)) known.set(key, look.light([p.data[i], p.data[i + 1], p.data[i + 2]])); return known.get(key); };
      const ratio = (a, b) => (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05), measured = [], faint = [];
      look.texts().filter(e => e.closest("#how")).forEach((e, n) => look.boxes(e).forEach((b, line) => {
        if (b.top < 0 || b.bottom > innerHeight) return;
        const colour = getComputedStyle(e).color, solidly = colour.startsWith("rgb(") && look.seen(e) === 1, own = solidly ? look.light(look.colour(colour)) : 0, strokes = []; let worst = solidly ? 99 : 0;
        const ink = look.colour(colour) || [0, 0, 0], inked = (p, i, by) => Math.max(...ink.map((v, c) => Math.abs(v - p.data[i + c]))) <= by;
        for (let y = Math.ceil(b.top * k); y < Math.floor(b.bottom * k); y++) for (let x = Math.max(0, Math.ceil(b.left * k)); x < Math.min(shown.width, Math.floor(b.right * k)); x++) { const i = (y * shown.width + x) * 4; worst = Math.min(worst, ratio(own, light(bare, i))); if (inked(alone, i, 12)) strokes.push(inked(shown, i, 24)); }
        const seen = strokes.length ? strokes.filter(Boolean).length / strokes.length : 0;
        measured.push(n + "/" + line);
        if (worst < 4.5 || seen < 0.97) faint.push(look.text(e).slice(0, 40) + ": " + worst.toFixed(2) + " behind, " + Math.round(seen * 100) + "% seen");
      }));
      return { measured, faint }; })"""

    def stands_out(self, page, where):
        """The lines of the section on the screen, each with a contrast of 4.5 at least, whatever is drawn there."""
        pictures = []
        for style in ("", "#how, #how * { color: transparent !important; text-decoration-color: transparent !important; transition: none !important }",
                      # The sky stays, in white: without it, Linux would smooth the letters in another way than in the other two pictures.
                      "#sky { filter: brightness(0) invert(1) } #how svg { visibility: hidden !important } #how, #how *, #how *::before, #how *::after { background: none !important; box-shadow: none !important }"):
            page.js(f"document.head.insertAdjacentHTML('beforeend', {'<style id=only>' + style + '</style>'!r})")
            pictures.append(page.call("Page.captureScreenshot", format="png")["data"])
            page.js("document.getElementById('only').remove()")
        lines = page.js(f"{self.LINES}({', '.join(map(repr, pictures))})")
        self.assertEqual(lines["faint"], [], where)
        return lines["measured"]

    ALL_LINES = "look.texts().filter(e => e.closest('#how')).flatMap((e, n) => look.boxes(e).map((b, line) => n + '/' + line))"

    def every_line(self, page, where, look=lambda y: None):
        """Go through the section and measure each of its lines."""
        measured, y, end = set(), page.js("document.getElementById('how').offsetTop"), page.js("document.documentElement.scrollHeight - innerHeight")
        while y is not None:
            self.move(page, y)
            look(y)
            measured.update(self.stands_out(page, (where, y)))
            y = None if y >= end else min(end, y + page.js("innerHeight") * 0.6)
        self.assertGreater(len(measured), 20, where)
        self.assertEqual([line for line in page.js(self.ALL_LINES) if line not in measured], [], (where, "never measured"))

    def test_every_word_stands_out_on_phones(self):                                                    # how B8
        for size in ((320, 360), (390, 844), (844, 390)):
            self.every_line(self.page(*size, density=2, before=FAST), size)

    def test_every_word_stands_out_on_larger_screens(self):                                            # how B8
        for size in ((720, 561), (1024, 768), (1440, 900), (2560, 1440)):
            self.every_line(self.page(*size, density=1 if size[0] > 2000 else 2, before=FAST), size)

    def test_words_lost_in_the_drawing_are_found(self):                                                # how B8: the checks above can fail
        page = self.page(1440, 900, where="#how", density=2, before=FAST)
        page.settle()
        self.assertGreater(len(self.stands_out(page, "as it is")), 10)
        for style in ("#how svg { background: #17335c; mask: none !important }", "#how .orbit::after { content: ''; position: absolute; inset: 0; background: #fff }", "#how h2 { color: #4f5d6d }",
                      "#how svg { z-index: 2; mask: none !important } #trails path { stroke: #fff !important; stroke-width: 7px !important } #trails g { opacity: 1 !important }",
                      "#how h2 { position: relative } #how h2::after { content: ''; position: absolute; left: 0; top: 0; width: 30%; height: 100%; background: #b7d2e6 }",
                      "#how .points p { color: rgb(20 26 39 / 0.6) }", "#how .points { opacity: 0.7 }"):
            with self.assertRaises(AssertionError, msg=style):
                self.broken(page, style, lambda: self.stands_out(page, style))
        page.scroll(page.js("document.querySelector('.steps').getBoundingClientRect().top + scrollY - 60"))
        self.assertGreater(len(self.stands_out(page, "the steps")), 10)
        for style in (".steps strong { color: transparent }", ".steps strong { color: #7a8597 }", ".steps span { color: #5b6b8c }"):
            with self.assertRaises(AssertionError, msg=style):
                self.broken(page, style, lambda: self.stands_out(page, style))

    # Text twice as large, in the two ways browsers have: every text of the section, as when a phone or Firefox enlarges text alone, or the size of text set in Chrome.
    DOUBLE = """(() => { const how = document.getElementById("how"), all = [how, ...how.querySelectorAll("*")].map(e => [e, parseFloat(getComputedStyle(e).fontSize)]);
      for (const [e, size] of all) e.style.fontSize = 2 * size + "px"; dispatchEvent(new Event("resize")); return all.every(([e, size]) => parseFloat(getComputedStyle(e).fontSize) === 2 * size); })()"""

    def large(self, *sizes):
        for size in sizes:
            for way in ("text alone", "Chrome's setting"):
                page = self.page(*size, before=FAST, reduced=True)
                if way == "text alone":
                    self.assertTrue(page.js(self.DOUBLE))
                else:
                    usual = page.js("parseFloat(getComputedStyle(document.querySelector('.points p')).fontSize)")
                    page.call("Page.setFontSizes", fontSizes={"standard": 32, "fixed": 26})
                    page.until(f"parseFloat(getComputedStyle(document.querySelector('.points p')).fontSize) >= {2 * min(usual, 16)}", 5)
                time.sleep(0.3)
                (self.around if page.js(self.RING) else self.listed)(page, (size, way))
                # The session above may be at work on its newest line: it isn't this section's.
                self.every_line(page, (size, way), lambda y: self.assertEqual(page.js("look.faults().filter(f => !f.startsWith('the newest line'))"), [], (size, way, y)))
                self.doCleanups()

    def test_twice_as_large_on_phones(self):                                                           # how B8
        self.large((320, 360), (320, 568), (390, 844), (844, 390))

    def test_twice_as_large_on_middle_screens(self):                                                   # how B8
        self.large((600, 360), (768, 1024), (1024, 768), (1280, 560))

    def test_twice_as_large_on_large_screens(self):                                                    # how B8
        self.large((1366, 768), (1440, 900), (1920, 1080), (2560, 1440))


class Sizes(Case):
    # Every text 30% longer: in the page and in what the session will say. It runs just before the page's own script.
    LONGER = """document.addEventListener("readystatechange", () => { if (document.readyState !== "interactive") return;
      const longer = t => t + (" " + t.trim()).repeat(2).slice(0, Math.ceil(t.trim().length * 0.3) + 1);
      const grow = root => { const walk = document.createTreeWalker(root, 4), all = []; while (walk.nextNode()) all.push(walk.currentNode);
        for (const n of all) if (n.data.trim() && !(n.parentElement && n.parentElement.closest("script, style, code, .clock, svg, title"))) n.data = longer(n.data.trimEnd()); };
      grow(document.body); document.querySelectorAll("template").forEach(t => grow(t.content));
      document.querySelectorAll("[data-say]").forEach(e => { e.dataset.say = longer(e.dataset.say); }); });\n"""

    def read(self, width, height, before=""):
        """Read the page from top to bottom, then play the session: every fault met, and every line and word shown."""
        # By hand first, on a page of its own: the reading scrolls by script, which also works where a visitor is stuck.
        self.push_down(self.page(width, height, touch=width < 900, before=FAST + before))
        page, found, seen = self.page(width, height, touch=width < 900, before=FAST + before), {}, set()

        def look(where):
            seen.update(page.js("look.words().filter(e => look.boxes(e).some(b => b.top >= 0 && b.bottom <= innerHeight)).map(look.text)"))
            faults = page.js("look.faults()")
            if faults:
                found[where] = faults

        between = [page.js(f"look.middle({i}, {part})") for i in range(6) for part in (0.12, 0.88)]
        # Closer looks where the two titles rise towards the menu.
        for start in (0, page.js("document.getElementById('dawn').offsetTop")):
            between += [start + height * part / 20 for part in range(1, 10)]
        for y in sorted([*page.js("[...look.stops(), look.middle(-0.35), look.middle(6, 0.35), ...look.ending()]"), *between]):
            page.scroll(y)
            look(round(y))
        page.js("document.getElementById('window').scrollIntoView({block: 'center', behavior: 'instant'})")
        asked = []
        for step in (0, 1, 0, 0):           # answer the question, try to go around the approval, approve, go to the commands
            page.until("document.querySelector('#acts button')")
            time.sleep(0.8)
            asked.append(page.js("look.lines().slice(-1)[0]"))
            look(f"session step {len(asked)}")
            self.scroll_by_hand(page, back=len(asked) == 4)
            page.js(f"document.querySelectorAll('#acts button')[{step}].click()")
            time.sleep(0.1)
        for line, words in zip(asked, ("per API key or per IP address?", "Intent: rate limiting", "Refused", "EVERYTHING MATCHES")):
            self.assertIn(words, line, "the newest line when the session waits")
        # Looking for faults proves nothing on a page that shows nothing: every text outside the session was met on the way.
        self.assertEqual([t for t in page.js("look.texts().filter(e => !e.closest('#window')).map(e => look.text(e))") if t not in seen], [])
        # The commands are on the screen now. Their buttons have room for their longest words, those of a refused clipboard.
        page.until(COMMANDS_SHOWN + " && document.activeElement.dataset.copy === 'command-1'", 5)
        self.rest(page)
        page.js(Install.REFUSE + "; 1")
        by_hand = page.js("(async () => { const all = [...document.querySelectorAll('[data-copy]')]; all.forEach(b => b.click()); "
                          "while (!all.every(b => b.textContent === 'Copy by hand')) await new Promise(r => requestAnimationFrame(r)); return look.faults(); })()")
        if by_hand:
            found["copy by hand"] = by_hand
        self.assertEqual(found, {}, (width, height))
        return page

    def scroll_by_hand(self, page, back):
        """What the transcript doesn't show can be reached: the end of a line taller than it, and at last the first line, then the last one again."""
        middle = "(() => { const r = document.getElementById('view').getBoundingClientRect(); return [r.left + r.width / 2, (Math.max(r.top, 0) + Math.min(r.bottom, innerHeight)) / 2]; })()"
        inside = "(() => {{ const v = document.getElementById('view').getBoundingClientRect(), l = document.getElementById('log').{}.getBoundingClientRect(); return {}; }})()"
        self.push(page, middle, -80, inside.format("lastElementChild", "l.bottom <= v.bottom + 1"))
        if back:
            self.push(page, middle, 80, inside.format("firstElementChild", "l.top >= v.top - 1 && l.bottom <= v.bottom + 1"))
            self.push(page, middle, -80, "!look.unread()")

    def test_the_faults_are_found_when_there_are_some(self):                                           # B10: the checks below can fail
        page = self.page(1440, 900, where="#install")
        self.wait_for(page, "Per API key")
        page.settle()
        self.assertEqual(page.js("look.faults()"), [])
        for style, expected in (("#commands { height: 90px; overflow: hidden }", "is cut by the box around it"),
                                ("#say { min-height: 0; height: 9px; overflow: hidden }", "is cut by its own box"),
                                ("#window { min-height: 0 !important; height: 300px }", "is cut by the box around it"),
                                ("body > div { z-index: 10 !important }", "is covered"),
                                ("#acts { position: relative; z-index: -1 }", "can't be pressed"),
                                ("#commands p a { pointer-events: none }", 'README on GitHub" can\'t be pressed'),
                                ("[data-copy] { margin-right: -60px }", "leaves its card"),
                                ("#view { flex: none !important; height: 40px }", "can't be read"),
                                ("#window::after { content: ''; position: absolute; width: 3000px; height: 1px } #window { overflow: visible }", "scrolls sideways"),
                                ("#install h2 { margin-bottom: -70px }", "overlap"),
                                ("[data-copy] { min-height: 0 !important; height: 30px }", "less than 44 pixels high"),
                                ("#window { position: relative; left: -600px }", "is covered"),
                                (".moment-text { display: none }", "missing: Claude asks"),
                                ("#stages { display: none }", "missing: Gaps"),
                                ("#say { visibility: hidden }", "so it asks.: see-through")):
            faults = self.broken(page, style, lambda: page.js("look.faults()"))
            self.assertTrue(any(expected in f for f in faults), (style, faults))
        # A small phone, at the approval: the intent card is taller than the transcript, so it must show from its start.
        page = self.session("Per API key", 320, 568, touch=True, before=FAST)
        page.js("document.getElementById('window').scrollIntoView({block: 'center', behavior: 'instant'})")
        time.sleep(0.8)
        self.assertEqual(page.js("look.faults()"), [])
        for style, expected in (("#window { min-height: 0 !important; height: 340px } #view { flex: 1 1 0 !important }", "can't be read"),
                                ("[data-copy] { margin-right: -14px }", "leaves its card")):
            faults = self.broken(page, style, lambda: page.js("look.faults()"))
            self.assertTrue(any(expected in f for f in faults), (style, faults))
        for place in ("0", "document.getElementById('view').scrollHeight"):
            page.js(f"document.getElementById('view').scrollTo({{top: {place}, behavior: 'instant'}})")
            self.assertTrue(any("can't be read" in f for f in page.js("look.faults()")), place)

    def test_a_very_small_phone(self):                                                                 # B10, how B8
        self.read(320, 568)

    def test_the_smallest_screen(self):                                                                # B10, how B8
        self.read(320, 360)

    def test_a_small_phone(self):                                                                      # B10, how B8
        self.read(360, 640)

    def test_a_phone(self):                                                                            # B10, how B8
        self.read(390, 844)

    def test_a_small_phone_held_sideways(self):                                                        # B10, how B8
        self.read(640, 360)

    def test_a_phone_held_sideways(self):                                                              # B10, how B8
        self.read(844, 390)

    def test_the_shortest_wide_screen(self):                                                           # B10, how B8
        self.read(600, 360)

    def test_an_older_phone_held_sideways(self):                                                       # B10, how B8
        self.read(667, 375)

    def test_a_tablet(self):                                                                           # B10, how B8
        self.read(768, 1024)

    def test_a_narrow_window(self):                                                                    # B10, how B8
        self.read(901, 700)

    def test_a_small_laptop(self):                                                                     # B10, how B8
        self.read(1280, 660)

    def test_a_laptop(self):                                                                           # B10, how B8
        self.read(1440, 900)

    def test_a_large_screen(self):                                                                     # B10, how B8
        self.read(1920, 1080)

    def test_a_very_large_screen(self):                                                                # B10, how B8
        self.read(2560, 1440)

    def longer(self, *size):
        """Read the page with longer texts, after making sure that they are: the page's, the session's lines and its card."""
        usual, page = self.session("Per API key", before=FAST), self.read(*size, before=self.LONGER)
        for what in ("look.lines()[0]", "document.querySelector('#log h3').textContent", "document.querySelector('#hero p').textContent", "document.querySelector('#stages li').textContent"):
            self.assertGreaterEqual(len(page.js(what)), 1.3 * len(usual.js(what)), what)

    def test_longer_words_on_a_phone(self):                                                            # B11, how B8
        self.longer(360, 800)

    def test_longer_words_on_a_laptop(self):                                                           # B11, how B8
        self.longer(1440, 900)


class Everyone(Case):
    def test_reduced_motion_steps_instead_of_moving(self):                                             # B12, how B7
        self.push_down(self.page(1000, 700, reduced=True))
        page = self.page(1000, 700, reduced=True)
        picture, skies, met = "document.getElementById('sky').toDataURL()", [], set()

        def go(where):
            page.js(f"scrollTo(0, {where})")
            page.js("new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")       # at once: two images, no glide
            met.update(page.js("look.texts().filter(e => look.seen(e) === 1).map(look.text)"))
            self.assertEqual(page.js("look.missing()"), [])

        go("0")
        self.assertEqual(page.js("['hero', 'head'].map(i => look.seen(document.getElementById(i)))"), [1, 1])
        for i, time_ in enumerate(TIMES):
            seen = []
            for part in (0.1, 0.5, 0.9):
                go(f"look.middle({i}, {part})")
                self.assertEqual([m for m in page.js("look.moments()") if m["seen"]], [{"time": time_, "seen": 1}])
                self.assertEqual(page.js("document.querySelectorAll('.moment')[%d].style.transform" % i), "none")
                seen.append(page.js(picture))
            self.assertEqual(len(set(seen)), 1, f"the sky moves during {time_}")
            skies.append(seen[0])
        self.assertEqual(len(set(skies)), 6, "the sky doesn't change from one moment to the next")
        go("document.getElementById('dawn').offsetTop")
        self.assertEqual(page.js("look.seen(document.getElementById('morning'))"), 1)
        go("document.getElementById('install').offsetTop")
        self.assertEqual(page.js("['window', 'commands', 'head'].map(i => look.seen(document.getElementById(i)))"), [1, 1, 1])
        for y in page.js("look.ending()"):
            go(str(y))
        go("document.getElementById('install').offsetTop")
        self.assertEqual([t for t in page.js("look.texts().filter(e => !e.closest('#window')).map(look.text)") if t not in met], [], "never shown")
        # How far the transcript is from its last line, at its closest over four images: a glide takes many more.
        at_the_end = ("(async () => { const v = document.getElementById('view'); let least = 1e9; for (let i = 0; i < 4; i++) { await new Promise(r => requestAnimationFrame(r)); "
                      "least = Math.min(least, v.scrollHeight - v.clientHeight - v.scrollTop); } return least; })()")
        moving = "document.getAnimations().filter(a => a.playState === 'running').length"
        for label in ("Per API key", "Approve", "Install it"):
            limit = time.time() + 40
            while not page.js(f"look.buttons().includes({label!r})"):
                self.assertEqual(page.js(moving), 0)
                self.assertLess(page.js(at_the_end), 2, "the transcript glides")
                self.assertEqual(page.js("[...document.querySelectorAll('#log > *')].filter(l => getComputedStyle(l).transform !== 'none' || +getComputedStyle(l).opacity !== 1).length"), 0)
                self.assertLess(time.time(), limit, f"{label} never comes")
            time.sleep(0.2)
            self.assertEqual(page.js("[...look.missing(), ...look.legible().faint, ...look.faults()]"), [], label)      # nothing waits for a movement that never comes
            page.js(f"look.press({label!r})")
        self.assertIn("EVERYTHING MATCHES THE INTENT.", page.js("look.lines()"))
        # On a phone the commands are further down: the page is there at once.
        page = self.session("Per API key", 390, 844, touch=True, reduced=True, before=FAST)
        page.js("look.press('Approve')")
        self.wait_for(page, "Install it")
        self.assertFalse(page.js(COMMANDS_SHOWN))
        page.js("look.press('Install it'); new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        self.assertTrue(page.js(COMMANDS_SHOWN), "the page glides to the commands")

    def test_without_javascript_everything_can_be_read(self):                                          # B13, how B7
        self.plain(scripts=False)

    def test_an_older_browser_gets_the_plain_page(self):                                               # B13, how B7, edge case
        self.plain(before="CSS.supports = () => false;")

    def plain(self, **options):
        for size in ((1440, 900), (360, 740)):
            page = self.page(*size, touch=size[0] < 900, **options)
            self.assertFalse(page.js("document.documentElement.classList.contains('js')"), "the page thinks it can run")
            self.push_down(page)
            self.assertEqual(page.js("look.moments()"), [{"time": t, "seen": 1} for t in TIMES])
            words = page.js("look.words().map(e => look.text(e)).join('\\n')")
            for part in ["Good morning.", "Your turn.", "1 open point", "You approved this.", "11 caught", "Stop blocked", "EVERYTHING MATCHES THE INTENT.", *COMMANDS, *How.TITLES, *(w for point in How.POINTS for w in point), "You approve behaviours, not tests."]:
                self.assertIn(part, words)
            self.assertTrue(page.js(f"[...document.links].some(a => a.href === {REPOSITORY!r} && look.seen(a) === 1)"))
            self.assertEqual(page.js("[...document.querySelectorAll('button')].filter(b => look.seen(b)).length"), 0)
            self.assertEqual(page.js("[...document.getElementById('log').children].filter(l => look.seen(l) < 1).map(l => l.textContent)"), [])
            self.assertLess(page.js("document.getElementById('view').scrollHeight - document.getElementById('view').clientHeight"), 2, "part of the transcript is hidden")
            measured = set()
            for y in range(0, page.js("document.documentElement.scrollHeight"), size[1] // 2):
                page.js(f"scrollTo(0, {y})")
                here = page.js("look.legible()")
                measured.update(here["measured"])
                self.assertEqual(here["faint"], [], (size, y))
                self.assertEqual(page.js("look.faults()"), [], (size, y))
            self.assertEqual([t for t in page.js("look.texts().map(e => look.text(e))") if t not in measured], [], "never measured")

    def test_a_hidden_ring_is_found(self):                                                             # B14: the check below can fail
        page = self.page(where="#install", before=FAST)
        self.wait_for(page, "Per API key")
        page.js("document.getElementById('view').focus()")
        page.press("Tab")
        self.assertGreaterEqual(self.ring(page), 3)
        self.assertLess(self.broken(page, "#acts button { clip-path: inset(0) }", lambda: self.ring(page)), 1.5)
        page.js("document.getElementById('view').focus({focusVisible: true})")
        self.assertGreaterEqual(self.ring(page), 3)
        for style in ("#view { outline: none !important }", "#view { outline-offset: 3px !important }", "#view { outline-color: #1b2030 !important }",
                      "#log::before { content: ''; position: absolute; z-index: 1; width: 3000px; height: 3000px; background: #141a27; left: 0; top: 0 } #view { position: relative }"):
            self.assertLess(self.broken(page, style, lambda: self.ring(page)), 3, style)

    def test_the_keyboard_shows_where_it_is_on_a_phone(self):                                          # B14: the opening has one more link there
        page, order = self.page(390, 844, before=FAST), []
        for _ in range(5):
            page.press("Tab")
            order.append(page.js("document.activeElement.id || document.activeElement.textContent.trim()"))
            self.assertGreaterEqual(self.ring(page), 3, f"no visible focus on {order[-1]}")
        self.assertEqual(order, ["Lodestar", "GitHub", "Try it", "How it works", "view"])

    def test_the_keyboard_alone_is_enough(self):                                                       # B14, how B7
        self.keyboard(["Lodestar", "How it works", "GitHub", "Try it"], 1440, 900)

    def test_the_keyboard_alone_is_enough_on_a_phone(self):                                            # B14, how B7
        self.keyboard(["Lodestar", "GitHub", "Try it"], 390, 844)

    def keyboard(self, menu, *size):
        page, order = self.page(*size, before=FAST), []
        name = "(() => { const e = document.activeElement; return e === document.body ? '' : e.id || e.textContent.trim(); })()"

        def tab_to(label):
            for _ in range(8):
                page.press("Tab")
                order.append(page.js(name))
                self.assertGreaterEqual(self.ring(page), 3, f"no visible focus on {order[-1]}")
                if order[-1] == label:
                    return
            self.fail(f"{label} is out of reach: {order}")

        tab_to("Try it")
        page.press("Enter")
        self.wait_for(page, "Per API key")
        # After each answer the focus goes back to the transcript, so the next Tab finds the next buttons.
        back = "document.activeElement.id === 'view'"
        tab_to("Per IP address")
        page.press("Enter")
        page.until(back, 5)
        self.wait_for(page, "Approve")
        tab_to("Let it code anyway")
        page.press("Enter")
        page.until(back, 5)
        page.until(f"look.lines().includes({REFUSED!r})")
        self.wait_for(page, "Approve")
        tab_to("Approve")
        page.press("Enter")
        page.until(back, 5)
        self.wait_for(page, "Install it")
        self.assertIn("EVERYTHING MATCHES THE INTENT.", page.js("look.lines()"))
        for link in How.LINKS:                   # to the end of the page
            tab_to(link)
        self.assertEqual(order, [*menu, "view", "Per API key", "Per IP address", "Approve", "Let it code anyway",
                                 "Approve", "Install it", "Play again", "Copy", "Copy", "README on GitHub", *How.LINKS])
        page.js("[...document.querySelectorAll('#acts button')][1].focus()")
        self.restart(page, lambda: page.press("Enter"))


class Contrast(Case):
    def check(self, width, height, density, **options):
        page, measured = self.page(width, height, density=density, before=FAST, **options), set()

        def look(where):
            here = page.js("look.legible()")
            measured.update(here["measured"])
            self.assertEqual(here["faint"], [], (width, height, density, where))
            if options.get("reduced"):           # Sizes reads the page for faults with its motion; here, without
                self.assertEqual(page.js("look.faults()"), [], (width, height, where))

        # Each moment seven times, from just after it has come to just before it leaves: the stars turn and the sky changes behind its words while it is shown. The opening three times more: its title rises towards the star.
        for y in page.js("[...look.stops(), ...[0.05, 0.1].map(part => document.getElementById('dawn').offsetTop + part * innerHeight), ...[0, 1, 2, 3, 4, 5].flatMap(i => [0.17, 0.33, 0.67, 0.8, 0.83, 0.855].map(part => look.middle(i, part))), ...[0.05, 0.1, 0.15].map(part => part * innerHeight), Math.max(0, look.under('hero') - innerHeight), ...look.ending()].sort((a, b) => a - b)"):
            self.move(page, y)
            look(round(y))
        # While the day breaks only the menu is there. Its words go from white to black where both reach 4.58 at best, less what a star takes.
        for part in range(20):
            self.move(page, page.js(f"look.middle(5, 0.87) + (document.getElementById('dawn').offsetTop - look.middle(5, 0.87)) * {part / 20}"))
            self.assertEqual(page.js("look.legible(4.2).faint"), [], (width, height, density, "daybreak", part))
        # While the last screen comes in, its words rise past the dark land.
        for part in range(1, 20):
            self.move(page, page.js(f"document.getElementById('dawn').offsetTop + (document.getElementById('install').offsetTop - document.getElementById('dawn').offsetTop) * {part / 20}"))
            look(f"last screen coming in, {part}")
        # While the visitor leaves it, the land sinks and the words on how it works come up in its place.
        for part in range(1, 20):
            self.move(page, page.js(f"(() => {{ const how = document.getElementById('how').offsetTop; return how - innerHeight * {1 - part / 20}; }})()"))
            look(f"how it works coming in, {part}")
        self.assertEqual([t for t in page.js("look.texts().filter(e => !e.closest('#window')).map(e => look.text(e))") if t not in measured], [], "never measured")
        for label in ("Per API key", "Let it code anyway", "Approve", "Install it"):
            self.wait_for(page, label)
            for part in ("window", "acts"):       # on the smallest screens the session is taller than the screen
                page.js(f"document.getElementById({part!r}).scrollIntoView({{block: 'center', behavior: 'instant'}})")
                time.sleep(0.5)
                look(label)
            self.assertIn(label, measured)
            page.js(f"look.press({label!r})")

    def test_a_faint_text_is_found(self):                                                              # B13, B15: the checks below can fail
        page = self.page(before=FAST)
        page.scroll(page.js("look.middle(1)"))
        time.sleep(0.4)
        self.assertEqual(page.js("look.legible()")["faint"], [])
        for style in ("color: #1b2350", "color: rgb(255 255 255 / 0.3)", "color: color-mix(in oklab, white 30%, transparent)", "background: rgb(255 255 255 / 0.8)",
                      "background: linear-gradient(rgb(255 255 255 / 0.8), rgb(0 0 0))"):
            faint = self.broken(page, ".moment-text { " + style + " !important }", lambda: page.js("look.legible()")["faint"])
            self.assertTrue(any("That page is now" in t for t in faint), (style, faint))
        page = self.session()
        time.sleep(0.8)
        self.assertEqual(page.js("look.legible()")["faint"], [])
        for style, expected in (("#say { opacity: 0.55 }", "Claude can"), ("#log .text-dim { opacity: 0.25 }", "Reading app"), ("#stages { opacity: 0 }", "Gaps")):
            faint = self.broken(page, style, lambda: page.js("look.legible()")["faint"])
            self.assertTrue(any(expected in t for t in faint), (style, faint))

    def test_on_a_laptop(self):                                                                        # B15, how B8
        self.check(1440, 900, 1)

    def test_on_a_dense_laptop(self):                                                                  # B15, how B8
        self.check(1440, 900, 2)

    def test_on_a_phone(self):                                                                         # B15, how B8
        self.check(390, 844, 1)

    def test_on_a_dense_phone(self):                                                                   # B15, how B8
        self.check(390, 844, 2)

    def test_on_a_dense_phone_held_sideways(self):                                                     # B15, how B8
        self.check(844, 390, 2)

    def test_on_a_small_dense_phone(self):                                                             # B15, how B8
        self.check(320, 568, 2)

    def test_on_a_short_phone(self):                                                                   # B15, how B8
        self.check(412, 600, 1)

    def test_on_a_short_laptop_window(self):                                                           # B15, how B8
        self.check(1440, 700, 1)

    def test_on_a_phone_with_reduced_motion(self):                                                     # B12, B15, how B8
        self.check(390, 844, 1, reduced=True)

    def test_on_a_phone_held_sideways_with_reduced_motion(self):                                       # B10, B12, B15, how B8
        self.check(667, 375, 1, reduced=True)

    def test_on_a_laptop_with_reduced_motion(self):                                                    # B12, B15, how B8
        self.check(1440, 900, 1, reduced=True)

    def crossing(self, sizes, step, **options):
        """From the top until the title is gone, a few pixels at a time: it is there at first, and never in front of the star."""
        for size in sizes:
            page = self.page(*size, before=FAST, **options)
            self.assertEqual(page.js("look.seen(document.querySelector('h1'))"), 1, (size, "at the top"))
            stars = []
            for y in range(0, size[1] // 2, step):
                self.move(page, y)
                stars.append(page.js("look.star() !== null"))
                self.assertEqual(page.js("[...look.legible().faint, ...look.faults()]"), [], (size, y))
            self.assertLess(page.js("look.seen(document.querySelector('h1'))"), 0.05, (size, "still there"))
            self.assertTrue(stars[-1], (size, "no star after it"))
            if not options.get("reduced"):       # it may wait for the title to go, but it never goes out and comes back
                self.assertEqual(stars, sorted(stars), (size, "the star blinks"))

    def test_the_title_never_crosses_the_star(self):                                                   # B15
        self.crossing(((412, 520), (412, 600), (360, 640), (360, 560)), 12)       # short phones: the title is near the star before it has faded

    # With reduced motion nothing fades: the words are there or not, whatever is behind them. Every layout, upright and sideways.
    def test_the_title_never_crosses_the_star_with_reduced_motion(self):                               # B10, B12, B15
        self.crossing(((320, 360), (320, 568), (360, 640), (375, 667), (360, 800), (390, 400), (414, 736), (412, 915), (430, 932), (500, 360), (599, 700), (768, 1024)), 10, reduced=True)

    def test_no_opening_word_crosses_the_star_sideways_with_reduced_motion(self):                      # B10, B12, B15
        self.crossing(((600, 360), (640, 360), (667, 375), (740, 360), (800, 360), (800, 480), (844, 390), (600, 560), (700, 540), (901, 561), (1440, 700), (1440, 900)), 10, reduced=True)

    # The two places where words move in front of something, the star and the dark land, walked four pixels at a time: a fault may last for a few pixels only.
    # In the section on how it works nothing is left behind the words but the sky. In the night between them, with reduced motion, the words stay in place and the sky only changes from one moment to the next: each moment is measured once.
    def walk(self, *sizes):
        for size in sizes:
            page = self.page(*size, before=FAST, reduced=True)
            faint, seen, y = [], set(), 0
            while y is not None:                 # 25 places at a time: on a slow machine, Chrome would take more than a minute to answer for the whole way
                found, texts, y = page.js("""(async y => {
                  const found = [], dawn = document.getElementById("dawn").offsetTop, how = document.getElementById("how").offsetTop, end = document.documentElement.scrollHeight - innerHeight, seen = new Set();
                  for (let places = 0; places < 25 && y <= end; places++, y = y >= innerHeight / 2 && y < dawn ? dawn : y < how ? y + 4 : y + innerHeight / 3) {
                    scrollTo({ top: y, behavior: "instant" });
                    await new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)));
                    const now = look.legible();
                    now.measured.forEach(t => seen.add(t));
                    if (now.faint.length) found.push([y, ...now.faint]);
                  }
                  return [found, [...seen], y <= end ? y : null];
                })(%s)""" % y)
                faint += found
                seen.update(texts)
            for i, moment in enumerate(TIMES):
                page.scroll(page.js(f"look.middle({i})"))
                now = page.js("look.legible()")
                self.assertIn(moment, now["measured"], size)
                faint += now["faint"]
            self.assertEqual(faint, [], size)
            self.assertGreater(len(seen), 15, (size, "hardly anything was measured"))

    def test_no_word_gets_faint_for_a_few_pixels_on_a_phone(self):                                     # B12, B15, how B8
        self.walk((320, 568), (360, 640), (390, 844))

    def test_no_word_gets_faint_for_a_few_pixels_elsewhere(self):                                      # B12, B15, how B8
        self.walk((320, 360), (667, 375), (768, 1024), (1440, 900))

    def test_the_page_is_the_same_wherever_it_was_measured(self):                                      # B1, B2, B10, B15, edge cases
        """Straight to "Try it", a phone turned in the night, a window resized there: the page is measured again on the way, and must then show what a page
        opened at that size shows, place by place."""
        for size, other in (((390, 844), (430, 932)), ((667, 375), (800, 400)), ((1200, 700), (1440, 900))):
            fresh, straight = self.page(*size, before=FAST, reduced=True), self.page(*size, where="#install", before=FAST, reduced=True)
            self.assertGreater(straight.js("scrollY"), 1000, "it opened at the top, where nothing can go wrong")
            ways = {"straight to the last screen": straight}
            for way, first in (("turned", size[::-1]), ("resized", other)):
                ways[way] = self.page(*first, before=FAST, reduced=True)
                self.move(ways[way], ways[way].js("look.middle(3)"))
                ways[way].resize(*size)
                time.sleep(0.3)
                self.assertEqual([m["time"] for m in ways[way].js("look.moments()") if m["seen"] > 0.99], [TIMES[3]], (size, way, "the moment on the screen changed"))
            dawn, last = fresh.js("['dawn', 'install'].map(id => document.getElementById(id).offsetTop)")
            for y in [*range(0, size[1] // 2, 25), *(fresh.js(f"look.middle({m})") for m in (0, 3, 5)), *(dawn + (last - dawn) * part / 8 for part in range(8))]:
                self.move(fresh, y)
                sky, *words = self.picture(fresh)
                self.assertEqual(fresh.js("[...look.legible().faint, ...look.faults()]"), [], (size, y))
                for way, page in ways.items():
                    self.move(page, y)
                    again, *others = self.picture(page)
                    self.assertEqual(others, words, (size, way, y))
                    self.assertLess(self.apart(again, sky), 4, (size, way, y))

    def test_the_page_is_measured_in_its_own_fonts(self):                                              # B15: where the words end decides where the sky is bright
        page = self.page(412, 600)
        page.js("window.before = true")
        page.call("Fetch.enable", patterns=[{"urlPattern": "*.woff2"}])        # load it again with fonts that come late, as on a slow line
        page.call("Page.navigate", url=self.url)
        page.until("!window.before && document.getElementById('hero')?.style.opacity")      # by now the page has measured itself once
        page.js(LOOK + "; 1")
        self.assertEqual(page.js("document.fonts.status"), "loading")
        for held in page.seen("Fetch.requestPaused"):
            page.call("Fetch.continueRequest", requestId=held["requestId"])
        page.until("document.fonts.status === 'loaded'")
        page.scroll(60)
        # The colours of the sky, not its exact pixels: Chrome draws them in one of two ways after a resize.
        seen = "[100 * document.getElementById('hero').style.opacity, ...[0.1, 0.3, 0.5, 0.6, 0.7, 0.8, 0.9, 0.96].flatMap(y => look.tint(0, y * innerHeight, innerWidth, 4))]"
        before = page.js(seen)
        self.assertLess(before[0], 99, "the title doesn't leave before it reaches the star")
        page.js("dispatchEvent(new Event('resize'))")      # measures everything again
        time.sleep(0.3)
        for now, then in zip(page.js(seen), before):
            self.assertAlmostEqual(now, then, delta=1)

    def test_on_the_smallest_screen(self):                                                             # B15, how B8
        self.check(320, 360, 1)

    def test_on_the_shortest_wide_screen(self):                                                        # B15, how B8
        self.check(600, 360, 1)


class Preview(Case):
    """What a chat shows beside a shared link. test_static checks the tags that lead to it."""
    # The average colour of each square of 30 pixels of a picture, by rows of 40 squares.
    SQUARES = """(async source => { const i = new Image(); i.src = source; await i.decode(); const c = document.createElement("canvas"), g = c.getContext("2d"), out = [];
      c.width = i.width; c.height = i.height; g.drawImage(i, 0, 0);
      for (let y = 0; y < i.height; y += 30) for (let x = 0; x < i.width; x += 30) { const d = g.getImageData(x, y, 30, 30).data, sum = [0, 0, 0]; for (let n = 0; n < d.length; n++) if (n % 4 < 3) sum[n % 4] += d[n] / 900; out.push(sum); }
      return out; })"""

    # How much of the orange shape in a part of an image is the logo of the page's header: what both cover, divided by what either covers.
    # The logo is laid where it should be, [scale, left, top], or else fitted to the shape: the icon draws it a little bolder.
    LOGO = """(async (source, [left, top, width, height], place) => { const i = new Image(); i.src = source; await i.decode(); const c = document.createElement("canvas"), g = c.getContext("2d"), logo = document.querySelector("#head svg path");
      c.width = i.width; c.height = i.height; g.drawImage(i, 0, 0); const d = g.getImageData(left, top, width, height).data, star = [], own = logo.getBBox();
      for (let n = 0; n < width * height; n++) if (d[4 * n] > 225 && d[4 * n + 1] > 85 && d[4 * n + 1] < 205 && d[4 * n + 2] < 110) star.push([n % width, Math.floor(n / width)]);
      if (!star.length) return 0;
      const [l, r, t, b] = [0, 1].flatMap(k => [Math.min(...star.map(p => p[k])), Math.max(...star.map(p => p[k])) + 1]), orange = new Set(star.map(([x, y]) => y * width + x));
      const at = place ? (x, y) => ({ x: 92 + (left + x - place[1]) / place[0], y: 178 + (top + y - place[2]) / place[0] }) : (x, y) => ({ x: own.x + (x - l) / (r - l) * own.width, y: own.y + (y - t) / (b - t) * own.height });
      let both = 0, either = 0;
      for (let y = 0; y < height; y++) for (let x = 0; x < width; x++) { const inside = logo.isPointInFill(at(x + 0.5, y + 0.5)), painted = orange.has(y * width + x); both += inside && painted; either += inside || painted; }
      return both / either; })"""

    def logo(self, page, kind, data, part, place=None):
        return page.js(f"{self.LOGO}('data:image/{kind};base64,{base64.b64encode(data).decode()}', {part}, {json.dumps(place)})")

    def squares(self, page, kind, data):
        return page.js(f"{self.SQUARES}('data:image/{kind};base64,{base64.b64encode(data).decode()}')")

    def changed(self, page, one, other, limit=12):
        """The squares, as (column, row), where two pictures differ by more than what JPEG and a system's own smoothing of letters explain."""
        one, other = self.squares(page, "jpeg", one), self.squares(page, "jpeg", other)
        self.assertEqual((len(one), len(other)), (840, 840))
        return [(n % 40, n // 40) for n, (a, b) in enumerate(zip(one, other)) if max(abs(x - y) for x, y in zip(a, b)) > limit]

    def test_the_picture_shows_the_page_s_logo_name_and_headline(self):                                # B21
        page, kept = self.page(), (chrome.DOCS / "preview.jpg").read_bytes()
        self.assertEqual(self.changed(page, kept, preview.picture(self.browser)), [], "the page changed: run python3 preview.py")
        # Its star is the page's logo: site.js draws the one, the header holds the other.
        shape = self.logo(page, "jpeg", kept, [preview.LEFT - 100, preview.TOP - 250, 330, 340], [preview.SIZE, preview.LEFT, preview.TOP])
        self.assertGreater(shape, 0.9, "the star of the sky isn't the header's logo: change it in site.js too")
        # Its comment holds the words that were drawn: they are the page's.
        self.assertIn(("Lodestar\n" + page.js("document.querySelector('h1').innerText.replace(/\\s+/g, ' ').trim()")).encode(), kept[:300])
        # Taking the logo away changes the picture where the logo is, and nowhere else. So does each line of words, and by enough for large, bright letters.
        for what, columns, rows, limit, least in (({"logo": 0.01}, range(28, 37), range(2, 12), 60, 10), ({"hide": "p"}, range(2, 10), range(2, 4), 30, 12),
                                                  ({"hide": "h1 > :first-child"}, range(2, 27), range(5, 12), 60, 45), ({"hide": "h1 > :last-child"}, range(2, 27), range(11, 15), 60, 27)):
            without = preview.picture(self.browser, **what)
            self.assertEqual([(x, y) for x, y in self.changed(page, kept, without) if x not in columns or y not in rows], [], what)
            self.assertGreaterEqual(len(self.changed(page, kept, without, limit)), least, what)

    def test_the_icon_is_the_logo(self):                                                               # B21
        page, kept = self.page(), (chrome.DOCS / "icon.png").read_bytes()
        self.assertGreater(self.logo(page, "png", kept, [0, 0, 180, 180]), 0.85, "the icon isn't the header's logo: change icon.svg too")
        kept, drawn = self.squares(page, "png", kept), self.squares(page, "png", preview.icon(self.browser))
        self.assertLess(max(abs(x - y) for a, b in zip(kept, drawn) for x, y in zip(a, b)), 6, "the logo changed: run python3 preview.py")
        self.assertGreater(max(red - blue for red, _, blue in kept), 120, "no orange star")
        self.assertLess(max(kept[0]), 60, "a corner that isn't filled shows white on a phone")


def tests_in(name):
    """The full names of the tests that a class or a test name selects."""
    suite = unittest.defaultTestLoader.loadTestsFromName(name, sys.modules[__name__])
    return [test.id().split(".", 1)[1] for test in suite] if isinstance(suite, unittest.TestSuite) else [name]


def run(name):
    """One test, with its own Chrome: (passed, what to print)."""
    text, start = io.StringIO(), time.time()
    result = unittest.TextTestRunner(stream=text).run(unittest.defaultTestLoader.loadTestsFromName(name, sys.modules[__name__]))
    good = result.wasSuccessful() and result.testsRun == 1 and not result.skipped
    return good, f"{'ok    ' if good else 'FAILED'} {name} ({time.time() - start:.0f} s)" + ("" if good else "\n" + text.getvalue())


def stop_with_the_run():
    """In each worker: when the run is killed, stop too, with the Chromes, instead of loading the machine for nobody."""
    parent = os.getppid()

    def watch():
        while os.getppid() == parent:
            time.sleep(1)
        for case in Case.__subclasses__():
            if "browser" in vars(case):
                vars(case)["browser"].close()
        os._exit(1)
    threading.Thread(target=watch, daemon=True).start()


def main():
    classes = [n for n, c in globals().items() if isinstance(c, type) and issubclass(c, Case) and c is not Case]
    names, start = [t for n in sys.argv[1:] or classes for t in tests_in(n)], time.time()
    with concurrent.futures.ProcessPoolExecutor(min(8, os.cpu_count() or 2), initializer=stop_with_the_run) as pool:
        results = []
        for good, text in pool.map(run, names):
            results.append(good)
            print(text, flush=True)
    passed = bool(results) and all(results)
    print(f"{len(results)} tests in {time.time() - start:.0f} s: {'OK' if passed else 'FAILED ' + ' '.join(n for n, good in zip(names, results) if not good)}")
    sys.exit(not passed)


if __name__ == "__main__":
    main()
