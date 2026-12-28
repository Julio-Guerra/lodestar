// The night sky and the playable session. Every word on the page lives in index.html; this file only moves them.
(() => {
"use strict";
const root = document.documentElement;
if (!root.classList.contains("js")) return;
const $ = id => document.getElementById(id);
const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));
const smooth = (a, b, v) => { v = clamp((v - a) / (b - a)); return v * v * (3 - 2 * v); };
const reduced = matchMedia("(prefers-reduced-motion: reduce)");
const wide = matchMedia("(min-width: 901px), (min-width: 600px) and (max-height: 560px)");   // as in src/style.css

/* ---------- The night ---------- */
const canvas = $("sky"), sky = canvas.getContext("2d"), layer = document.createElement("canvas"), stars = layer.getContext("2d");
const hero = $("hero"), night = $("night"), stage = $("stage"), dawn = $("dawn"), morning = $("morning"), last = $("install"), how = $("how"), trails = $("trails"), head = $("head");
const closing = [...last.querySelectorAll("h2, h3, p")].filter(e => !e.closest("#window"));
const moments = [...document.querySelectorAll(".moment")], hours = moments.map(m => +m.dataset.hours), count = moments.length;
let W, H, S, D, below, room, full, poleX, poleY, reach, wordsRight, wordsTop, slide, soft, size, leave, left, gone, waits, lines, low, dusk, pole = 1;   // S stays put when a phone's address bar folds away; full reaches under it

// The same stars on every visit.
let seed = 7;
const random = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const field = Array.from({ length: 560 }, () => ({ r: Math.sqrt(random()), a: random() * 2 * Math.PI, m: random() ** 2.4,
  c: ["255,255,255", "205,222,255", "255,226,196"][Math.floor(random() * 3)] }));

const hex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
const light = c => c.map(v => v / 255).map(v => v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4).reduce((sum, v, i) => sum + v * [0.2126, 0.7152, 0.0722][i], 0);   // as contrast is counted
const rgb = (c, o = 1) => `rgba(${c.map(Math.round)},${o})`;
// The sky from dusk to dawn: how far the night has gone, then the colour at the zenith, the middle, low down and the horizon.
const SKIES = [
  [0, "#1E2354", "#4A3F78", "#B4627A", "#F79A55"], [0.13, "#0E1436", "#1B2350", "#2F3468", "#5A4672"],
  [0.24, "#070B20", "#0C1330", "#131C40", "#1B2650"], [0.82, "#070B20", "#0C1330", "#131C40", "#1D2A56"],
  [0.9, "#1C3566", "#41619A", "#A58CA6", "#F2A277"], [1, "#7FB0DA", "#B7D2E6", "#F6DCBF", "#FFC183"],
].map(k => [k[0], ...k.slice(1).map(hex)]);
const DAY = ["#86BCE4", "#C6DFF0", "#EDF4F7", "#FFE6C4"].map(hex);
function skyAt(p, day) {
  let i = 0;
  while (i < SKIES.length - 2 && p > SKIES[i + 1][0]) i++;
  const t = clamp((p - SKIES[i][0]) / (SKIES[i + 1][0] - SKIES[i][0]));
  return DAY.map((c, j) => mix(mix(SKIES[i][j + 1], SKIES[i + 1][j + 1], t), c, day));
}

// A box on the screen, at its place on the page: the page can be measured anywhere, a visitor may have come straight to the end.
const onPage = b => ({ left: b.left, right: b.right, top: b.top + scrollY, bottom: b.bottom + scrollY });
function measure() {
  D = Math.min(devicePixelRatio || 1, 2); W = root.clientWidth; H = innerHeight; S = stage.offsetHeight; full = Math.max(H, canvas.offsetHeight);
  canvas.width = layer.width = W * D; canvas.height = layer.height = full * D;
  poleX = W * (wide.matches ? 0.715 : 0.5); poleY = S * (wide.matches ? 0.4 : 0.25);
  const box = moments[0].parentElement;   // where the words are: right of them, or above them, the stars can shine
  wordsRight = box.offsetLeft + box.offsetWidth;
  wordsTop = box.offsetTop + Math.min(...moments.map(m => m.firstElementChild.offsetTop));
  // How low the words reach. The bright colours stay under them: on a phone or a short window they slide towards the horizon,
  // and when even that isn't enough for the opening words, on a very short screen, they are softened.
  const end = (hero.offsetTop + hero.offsetHeight - (wide.matches ? 0 : 10)) / H, lowest = Math.max(end, (box.offsetTop + Math.max(...moments.map(m => m.offsetTop + m.offsetHeight))) / H);
  slide = wide.matches ? smooth(0.7, 0.74, lowest) : 1; soft = 0.85 * clamp((end - 0.816) / 0.06);
  size = wide.matches ? clamp(S / 700, 0.6, 1) * 0.66 : clamp(S / 640, 0.55, 1) * 0.42;
  // On a phone the title rises towards the star. It has begun to fade when it gets there, faster when it starts close; when it is in front of it from the
  // start, the star waits for it to go. It never leaves before its last line has been on the screen. With reduced motion it goes at once.
  const meet = wide.matches ? 1 : (hero.offsetTop - poleY - 24 * size - 4) / S, seen = (hero.offsetTop + hero.offsetHeight - H) / S;
  leave = Math.max(clamp(meet - 0.042, 0, 0.12), seen); left = Math.max(leave + 0.2, Math.min(0.42, meet / 0.095));
  waits = +(smooth(leave, left, meet) < 0.02); gone = Math.max(0.27, seen);
  // Every line of words that scrolls, to know when one passes in front of the star.
  lines = [...hero.children, morning, ...closing].flatMap(e => {
    const texts = document.createTreeWalker(e, NodeFilter.SHOW_TEXT), range = document.createRange(), found = [];
    while (texts.nextNode()) {
      const box = onPage(texts.currentNode.parentElement.getBoundingClientRect());   // a font's own box is taller than its line
      range.selectNodeContents(texts.currentNode);
      for (const b of [...range.getClientRects()].map(onPage)) found.push({ e, from: b.left, to: b.right, top: Math.max(b.top, box.top), bottom: Math.min(b.bottom, box.bottom) });
    }
    return found;
  });
  dusk = night.offsetTop;
  below = how.offsetTop; room = Math.max(1, onPage(how.querySelector("h2").getBoundingClientRect()).top - below + S - H);   // what comes on the screen before its first words
  low = closing.map(e => onPage(e.getBoundingClientRect()).bottom);
  reach = Math.hypot(Math.max(poleX, W - poleX), Math.max(poleY, H - poleY)) * 1.02;
}
// How far the land has sunk. When the install screen is taller than the window, it goes away so words never stay on it.
// Otherwise it goes as the visitor leaves that screen, before the next words come up. past: 0 until then, 1 when they do.
const sunk = (day, past) => (full - H * 0.76) * Math.max(last.offsetHeight > S + 2 ? smooth(0, 0.7, day) : 0, past);
const ridgeY = (x, base, height, s) => H - base - height * (Math.sin(x / W * 5.1 * (wide.matches ? 1 : 0.6) + s) * 0.5 +
  Math.sin(x / W * 11.7 + s * 2.3) * 0.22 + Math.sin(x / W * 27 + s * 4) * 0.06);
function ridge(base, height, s, colour) {
  sky.beginPath(); sky.moveTo(0, full + 2);
  for (let x = 0; x <= W + 6; x += 6) sky.lineTo(x, ridgeY(x, base, height, s));
  sky.lineTo(W + 6, full + 2); sky.fillStyle = colour; sky.fill();
}

/* p: the night so far, 0 to 1. pos: moments passed, 0 to 6. time: hours since the first one. day: from morning to full daylight. past: out of the install screen. */
function draw(p, pos, time, day, past = 0) {
  const w = wide.matches, c = skyAt(p, day), dim = soft * (1 - smooth(0, 0.13, p)), g = sky.createLinearGradient(0, 0, 0, H);
  sky.setTransform(D, 0, 0, D, 0, 0);
  [[0, 0], [0.45, 0.6], [0.74, 0.88], [0.92, 0.97]].forEach(([high, low], i) => g.addColorStop(high + (low - high) * slide, rgb(i > 1 ? mix(c[i], c[1], dim) : c[i])));
  sky.fillStyle = g; sky.fillRect(0, 0, W, full);

  // Stars turn 15 degrees an hour around the pole and leave their trail, as on a long exposure.
  const shown = 0.28 * (1 - smooth(0, 0.1, p)) + smooth(0.03, 0.2, p) * (1 - smooth(0.8, 0.95, p)), turn = time * 15 * Math.PI / 180;
  stars.setTransform(D, 0, 0, D, 0, 0); stars.globalCompositeOperation = "source-over"; stars.clearRect(0, 0, W, full); stars.lineCap = "round";
  for (const s of field) {
    const r = 22 + s.r * reach, a = s.a - turn, alpha = shown * (0.2 + s.m * 0.8);
    if (alpha < 0.02) continue;
    stars.strokeStyle = `rgba(${s.c},${alpha * 0.62})`; stars.lineWidth = 0.55 + s.m * 1.5;
    if (turn > 0.002) { stars.beginPath(); stars.arc(poleX, poleY, r, a, s.a); stars.stroke(); }
    stars.fillStyle = `rgba(${s.c},${alpha})`; stars.beginPath();
    stars.arc(poleX + Math.cos(a) * r, poleY + Math.sin(a) * r, 0.6 + s.m * 1.15, 0, 7); stars.fill();
  }
  // Dim them behind the words.
  const veil = w ? stars.createLinearGradient(wordsRight + W * (S > 560 ? 0.13 : 0.1), 0, wordsRight - W * (S > 560 ? 0.12 : 0.02), 0) : stars.createLinearGradient(0, wordsTop - H * 0.13, 0, wordsTop + H * 0.02);
  veil.addColorStop(0, "#000"); veil.addColorStop(1, "rgba(0,0,0,0.1)");
  stars.globalCompositeOperation = "destination-in"; stars.fillStyle = veil; stars.fillRect(0, 0, W, full);
  const top = stars.createLinearGradient(0, 48, 0, 110);   // and behind the menu
  top.addColorStop(0, "rgba(0,0,0,0.3)"); top.addColorStop(1, "#000"); stars.fillStyle = top; stars.fillRect(0, 0, W, full);
  sky.setTransform(1, 0, 0, 1, 0, 0); sky.drawImage(layer, 0, 0); sky.setTransform(D, 0, 0, D, 0, 0);

  // The fixed point, brighter after the human's yes. Like any star, it goes out in full daylight.
  const lock = smooth(1.05, 1.5, pos), glow = (0.34 + 0.4 * lock) * (1 - 0.55 * smooth(0.88, 1, p)), spread = w ? 190 : 110;
  const halo = sky.createRadialGradient(poleX, poleY, 0, poleX, poleY, spread);
  sky.globalAlpha = (1 - smooth(0.1, 0.7, day)) * pole;
  halo.addColorStop(0, `rgba(255,178,51,${glow})`); halo.addColorStop(0.3, `rgba(255,140,50,${glow * 0.32})`); halo.addColorStop(1, "rgba(255,120,40,0)");
  sky.fillStyle = halo; sky.fillRect(poleX - spread, poleY - spread, spread * 2, spread * 2);
  const k = size * (1 + 0.12 * lock), fire = sky.createLinearGradient(0, 52, 0, 202);
  sky.save(); sky.translate(poleX, poleY); sky.scale(k, k); sky.translate(-92, -178);
  fire.addColorStop(0, "#FFC04D"); fire.addColorStop(1, "#FF6A2B"); sky.fillStyle = fire;
  sky.beginPath(); sky.moveTo(84, 52); sky.lineTo(98, 170); sky.lineTo(196, 176); sky.lineTo(64, 202); sky.closePath(); sky.fill();
  sky.restore(); sky.globalAlpha = 1;

  // The land.
  const near = mix(c[1], [12, 11, 36], 0.9 - 0.12 * smooth(0.86, 1, p)), far = mix(mix(c[1], c[3], 0.3), [24, 20, 66], 0.62 - 0.22 * smooth(0.86, 1, p));
  root.style.backgroundColor = rgb(c[0]);   // a phone's status bar takes the colour of the sky
  sky.save();
  sky.translate(0, sunk(day, past));
  ridge(H * 0.085, H * 0.075, 1.2, rgb(far));
  const x = W * (w ? 0.8 : 0.76), y = ridgeY(x, H * 0.035, H * 0.06, 3.9) + 3;
  sky.fillStyle = rgb(near); sky.fillRect(x - 19, y - 22, 38, 26); sky.fillRect(x + 9, y - 40, 6, 14);
  sky.beginPath(); sky.moveTo(x - 25, y - 21); sky.lineTo(x, y - 40); sky.lineTo(x + 25, y - 21); sky.fill();
  ridge(H * 0.035, H * 0.06, 3.9, rgb(near));
  // You say yes, you turn off the light. It is on again in the morning.
  const light = (1 - smooth(1.5, 1.85, pos)) + smooth(0.9, 0.93, p);
  if (light > 0.01) {
    const lamp = sky.createRadialGradient(x - 3, y - 11, 0, x - 3, y - 11, 46);
    lamp.addColorStop(0, `rgba(255,190,90,${0.5 * light})`); lamp.addColorStop(1, "rgba(255,190,90,0)");
    sky.fillStyle = lamp; sky.fillRect(x - 50, y - 58, 96, 96); sky.fillStyle = `rgba(255,205,120,${light})`; sky.fillRect(x - 8, y - 15, 10, 9);
  }
  sky.restore();
}

const fade = (e, o, shown = "visible") => { e.style.opacity = o; e.style.visibility = o < 0.02 ? "hidden" : shown; };
let at = scrollY, drawn = -1, place = null, spot = null, stay = null, held = null, ink = "";   // place: in the night, spot: in how it works, stay: on the install screen
// What a visitor looks at on the install screen: the session or the commands, whichever shows more of itself, and where the middle of the window is in it.
function looked() {
  const [session, copy] = [$("window"), $("commands")].map(e => ({ e, ...onPage(e.getBoundingClientRect()) })).map(b => ({ ...b, seen: (Math.min(b.bottom, at + S) - Math.max(b.top, at)) / Math.min(b.bottom - b.top, S) }));
  const most = copy.seen > session.seen ? copy : session;
  return { e: most.e, part: clamp((at + S / 2 - most.top) / (most.bottom - most.top)), size: [W, S].join(), from: at - last.offsetTop };
}
function frame() {
  const target = scrollY, still = reduced.matches;
  at = still ? target : at + (target - at) * 0.13;
  if (Math.abs(target - at) < 0.4) at = target;
  if (at !== drawn) {
    drawn = at;
    const start = night.offsetTop, range = night.offsetHeight - S, end = dawn.offsetTop, step = still ? Math.round : v => v;
    const pos = (at - start) / range * count, above = e => (e.offsetTop - at) / S;
    place = pos > 0 && pos < count ? pos : null;
    // With reduced motion, the sky jumps from the middle of one moment to the middle of the next.
    let seen = pos, y = at;
    if (still) {
      seen = pos < 0 ? 0 : pos >= count ? count : Math.floor(pos) + 0.5;
      y = pos < 0 ? 0 : pos >= count ? (above(dawn) > 0.5 ? start + range : above(last) > 0.5 ? end : last.offsetTop) : start + seen / count * range;
    }
    moments.forEach((m, i) => {
      const d = pos - i, into = smooth(i ? 0 : -0.02, 0.16, d), out = smooth(0.86, 1, d);
      fade(m, still ? +(d >= 0 && d < 1) : into * (1 - out));
      m.style.transform = still ? "none" : `translateY(${(1 - smooth(0, 0.2, d)) * 26 - smooth(0.84, 1, d) * 20}px)`;
    });
    const w = wide.matches;
    // Words are gone before they slide under the menu, whose own end 50 pixels down.
    const clear = (e, screen) => smooth(0, clamp(e.offsetTop - screen - 50, 1, S * 0.14), e.offsetTop - at - 50);
    const opening = still ? +(at <= gone * S) : 1 - smooth(leave, left, at / S);
    fade(hero, opening);
    for (const words of hero.children) fade(words, step(clear(words, 0)), "inherit");
    fade(morning, step(Math.min((1 - smooth(w ? 0.14 : 0.01, w ? 0.4 : 0.13, above(dawn))) * (1 - smooth(0.12, 0.42, -above(dawn))), clear(morning, dawn.offsetTop))));
    fade(head, step(1 - smooth(0, 0.06, -above(last))));
    const p = clamp(y / end), day = clamp((y - end) / (last.offsetTop - end)), i = clamp(Math.floor(seen), 0, count - 1);
    const under = at + S - below, past = still ? +(under > 1) : clamp(under / room);
    if (!still && under > 0) trails.setAttribute("transform", `rotate(${(at - below) / S * 24})`);   // the work turns around the intent, which stays put
    if (at !== held) {                       // after a turn, nothing is noted before the visitor scrolls: a phone turned back finds what it showed first
      held = null;
      spot = under > S / 2 ? (at - below) / how.offsetHeight : null;
      stay = spot === null && at > last.offsetTop - S / 2 ? looked() : null;
    }
    // The install screen's words come out as they rise above the land and the house: dark on dark, they couldn't be read before.
    const land = H - Math.max(H * 0.145, H * 0.082 + 44) + sunk(day, past), there = smooth(0.9, 1, (at - end) / (last.offsetTop - end));
    closing.forEach((e, i) => { e.style.opacity = Math.max(there, step(smooth(0, 24, land - low[i] + at)), 0.1); });
    // The star goes out while words that can be read pass in front of it.
    pole = 1 - Math.max(waits * opening, ...lines.map(({ e, from, to, top, bottom }) => {
      if (to < poleX - 28 * size - 4 || from > poleX + 104 * size + 4) return 0;
      const near = Math.min(bottom - at - (poleY - 126 * size), poleY + 24 * size - (top - at)) + 4;
      return step(smooth(0, 4, near)) * smooth(0.975, 0.99, e.style.opacity * (e.parentElement === hero ? opening : 1));
    }));
    draw(p, seen, seen <= 0 ? 0 : hours[i] + ((hours[i + 1] ?? hours[i]) - hours[i]) * clamp(seen - i), day, past);
    const wanted = p > 0.925 ? "#141a27" : "#fff";
    if (wanted !== ink) root.style.setProperty("--ink", ink = wanted);
    // The top of the sky brightens later than the rest: the menu turns dark when dark words read better there, black at first, since our ink would be too faint.
    const [high, middle] = skyAt(p, day), bright = light(mix(high, middle, 72 / H));
    head.style.setProperty("--ink", bright > 0.3 ? "#141a27" : bright > 0.179 ? "#000" : "#fff");
  }
  requestAnimationFrame(frame);
}
function relayout() {
  const screen = S, start = dusk, was = below, moment = place, read = spot, shown = stay;
  measure(); drawn = -1;
  const moved = S !== screen || dusk !== start;
  // A turned phone, or a window that changes size, keeps the moment it was showing, what it showed of the install screen, or its place in how it works, wherever they now start.
  if (moved && moment !== null) scrollTo({ top: night.offsetTop + moment / count * (night.offsetHeight - S), behavior: "instant" });
  else if ((moved || below !== was) && read !== null) scrollTo({ top: below + read * how.offsetHeight, behavior: "instant" });
  else if ((moved || below !== was) && shown) {
    const b = onPage(shown.e.getBoundingClientRect()), first = last.offsetTop, end = b.bottom - S;
    let y = clamp(b.top + shown.part * (b.bottom - b.top) - S / 2, Math.min(b.top, end), Math.max(b.top, end));      // whole when it fits, else nothing but it,
    if (end > b.top && shown.e === $("commands")) y = b.top;      // and the commands from the first one
    y = shown.size === [W, S].join() ? first + shown.from : clamp(y, first, Math.max(first, below - S));
    scrollTo({ top: y, behavior: "instant" });
  }
  else return;
  at = held = scrollY;
}
addEventListener("resize", relayout);
document.fonts.addEventListener("loadingdone", relayout);   // the words take another place in their own fonts
wide.addEventListener("change", relayout);   // Safari tells the new size before it switches layouts
measure(); frame();

/* ---------- Copying the install commands ---------- */
const commands = $("commands"), list = commands.querySelector("ol");
for (const button of commands.querySelectorAll("[data-copy]")) {
  const code = $(button.dataset.copy), idle = button.textContent;
  let timer;
  button.addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(code.textContent); button.textContent = "Copied"; }
    catch { getSelection().selectAllChildren(code); button.textContent = "Copy by hand"; }
    clearTimeout(timer); timer = setTimeout(() => { button.textContent = idle; }, 2500);
  });
}

/* ---------- The playable session: it runs on its own and waits only where a person decides ---------- */
const log = $("log"), view = $("view"), say = $("say"), acts = $("acts");
const script = [...log.children], refusals = [...$("refusals").content.children];
const sleep = ms => new Promise(done => setTimeout(done, ms));
let answer = "key";
// Keep the newest line in sight: its end, or its start when it is taller than the window.
function follow(behavior = reduced.matches ? "instant" : "smooth") {
  const newest = log.lastElementChild;
  if (!newest) return;
  const start = newest.getBoundingClientRect().top - view.getBoundingClientRect().top + view.scrollTop - 10;
  view.scrollTo({ top: Math.min(start, view.scrollHeight - view.clientHeight), behavior });
}
new ResizeObserver(() => follow("instant")).observe(view);   // the controls below grow and shrink

function show(node) {
  const line = node.cloneNode(true);
  delete line.dataset.approved;
  for (const part of line.querySelectorAll("[data-when]")) part.hidden = part.dataset.when !== answer;
  line.classList.add("motion-safe:animate-line");
  log.append(line);
  follow();
  return line;
}
function ask(name, turn = 0) {
  const content = $("ask-" + name).content.cloneNode(true), lines = content.querySelectorAll("p"), buttons = content.querySelectorAll("button");
  say.textContent = lines[Math.min(turn, lines.length - 1)].textContent;
  acts.replaceChildren(...buttons);
  return new Promise(done => buttons.forEach(button => button.addEventListener("click", () => {
    const value = button.dataset.value, focused = document.activeElement === button;
    if (value === "install") return install();
    acts.replaceChildren();
    if (focused) view.focus({ preventScroll: true });   // keep a keyboard visitor inside the session
    done(value);
  })));
}
// The row of stages: those before this one are done, those after it are still to come, even if they had been reached.
const stages = [...$("stages").children];
function setStage(name) {
  const now = name === "done" ? stages.length : stages.findIndex(s => s.dataset.stage === name);
  stages.forEach((s, i) => {
    s.dataset.state = i < now ? "done" : i === now ? "running" : "pending";
    if (i === now) s.setAttribute("aria-current", "step"); else s.removeAttribute("aria-current");
  });
}
function install() {
  commands.scrollIntoView({ block: "nearest", behavior: reduced.matches ? "instant" : "smooth" });
  commands.querySelector("[data-copy]").focus({ preventScroll: true });
}
async function play() {
  for (;;) {
    log.replaceChildren(); delete list.dataset.ready; answer = "key";
    for (const node of script) {
      const { pause = 0, wait = 0, say: words, ask: question, stage } = node.dataset;
      if (+pause) await sleep(+pause);
      if (stage) setStage(stage);
      if (words) { say.textContent = words; acts.replaceChildren(); }
      if (+wait) await sleep(+wait);
      const line = show(node);
      if (question === "question") answer = await ask("question");
      if (question === "approval") {
        for (let tries = 0; await ask("approval", tries) === "no"; tries++) {
          const i = tries * 2 % refusals.length;
          show(refusals[i]); await sleep(450); show(refusals[i + 1]);
        }
        line.dataset.approved = "";
        view.scrollTo({ top: view.scrollHeight, behavior: reduced.matches ? "instant" : "smooth" });   // the card has just grown by a line
      }
      if (question === "end") { setStage("done"); list.dataset.ready = ""; await ask("end"); }   // "Play again" starts over
    }
  }
}
log.replaceChildren();
new IntersectionObserver((seen, watch) => {
  if (seen.some(s => s.isIntersecting)) { watch.disconnect(); play(); }
}, { threshold: 0.2 }).observe($("window"));
})();
