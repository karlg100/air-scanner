// The aircraft map: everything heard on 1090 MHz drawn over an outline map that is part of the scanner (ui/geo.json), so no
// map service sees where you are. The Decoded page calls DEC_VIEW.aircraft with its slot and the aircraft after each refresh.
const AC = {el: null, cv: null, items: [], home: null, st: null, geo: null, view: null, auto: true, sel: null, hits: [], live: null, timer: null, drag: null};
const AC_NOW = 180;                                          // heard within this many seconds: drawn solid
const acPos = a => a.pos_ts || a.last;                      // when it was there: some go on sending without a position
const acFt = a => { const d = a.data || {}; return d.on_ground ? 0 : d.altitude_ft ?? d.altitude_gnss_ft ?? null; };
// height as colour: low is warm, high is cool
const acCol = ft => ft == null ? css("--muted") : `hsl(${Math.round(18 + 255 * clamp(ft / 42000, 0, 1))} 82% ${isDark() ? 62 : 42}%)`;
const merc = lat => Math.log(Math.tan(Math.PI / 4 + clamp(lat, -85, 85) * Math.PI / 360)) * 180 / Math.PI, unmerc = y => (2 * Math.atan(Math.exp(y * Math.PI / 180)) - Math.PI / 2) * 180 / Math.PI;
function acDist(a, b){                                       // nautical miles and bearing from a to b
  const r = Math.PI / 180, p = a[0] * r, q = b[0] * r, d = (b[1] - a[1]) * r;
  const h = Math.sin((q - p) / 2) ** 2 + Math.cos(p) * Math.cos(q) * Math.sin(d / 2) ** 2;
  return [6880.13 * Math.asin(Math.min(1, Math.sqrt(h))), (Math.atan2(Math.sin(d) * Math.cos(q), Math.cos(p) * Math.sin(q) - Math.sin(p) * Math.cos(q) * Math.cos(d)) / r + 360) % 360];
}

function geoLines(L, step){                                  // see scripts/build-geo.py
  return L.map(s => {
    const p = []; let i = 0, y = 0, x = 0;
    const v = () => { let r = 0, k = 0, c; do { c = s.charCodeAt(i++) - 63; r |= (c & 31) << k; k += 5; } while (c >= 32); return r & 1 ? ~(r >> 1) : r >> 1; };
    let x0 = 999, x1 = -999, y0 = 999, y1 = -999;
    while (i < s.length) { y += v(); x += v(); const X = x * step, Y = merc(y * step); p.push(X, Y); x0 = Math.min(x0, X); x1 = Math.max(x1, X); y0 = Math.min(y0, Y); y1 = Math.max(y1, Y); }
    return {p, x0, x1, y0, y1};
  });
}
async function acGeo(){
  if (AC.geo) return; AC.geo = {};
  try { const g = await j("/ui/geo.json"); for (const k of ["coast", "lakes", "countries", "states"]) AC.geo[k] = geoLines(g[k], g.step); AC.geo.airports = g.airports; acDraw(); }
  catch(e) { AC.geo = null; }
}

const DEC_VIEW_AIRCRAFT = (el, items) => {
  if (AC.el !== el || !el.querySelector(".acmap")) {
    AC.el = el; el.innerHTML = `<div class="acbar"><b id="ac-n"></b><span class="mutedc" id="ac-note"></span><span class="sp"></span>
      <button class="btn sm" id="ac-fit" title="Show every aircraft">Fit</button><button class="btn sm" id="ac-live"></button></div>
      <div class="acmap"><canvas tabindex="0" role="img" aria-label="Map of the aircraft heard"></canvas><div class="accard" hidden></div>
      <div class="ackey" aria-hidden="true"><span>ground</span><i></i><span>40,000 ft</span></div></div><div class="acmsg bdlg-msg" role="status"></div>`;
    AC.cv = el.querySelector("canvas"); el.querySelector(".ackey i").style.background = `linear-gradient(90deg,${[0, 10, 20, 30, 40].map(k => acCol(k * 1000)).join(",")})`;
    acWire(el); new ResizeObserver(acDraw).observe(AC.cv.parentNode); acGeo(); acStatus();
  }
  AC.items = items; if (AC.auto) acFit(); acDraw(); acHead();
};
DEC_VIEW_AIRCRAFT.trail = true;
if (typeof DEC_VIEW !== "undefined") DEC_VIEW.aircraft = DEC_VIEW_AIRCRAFT;

function acHead(){
  const n = AC.items.filter(a => nowS() - a.last < AC_NOW).length, p = AC.items.filter(a => a.lat != null).length, S = AC.st;
  AC.el.querySelector(".acmap").classList.toggle("nomap", !p);                                  // nothing to place: leave the room to the list
  put($("#ac-n"), `${n} aircraft now`);
  put($("#ac-note"), `${p ? `${p} on the map` : "none has sent its position yet"}${AC.items.length > n ? `, ${AC.items.length} in this window` : ""}` + (S && !AC.live && S.band_rx && +S.listen_s ? ` · listens ${S.listen_s} s every ${S.every_s} s` : "") + (S && !S.home ? " · set the scanner's position under Pictures to see distances" : ""));
  const b = $("#ac-live"); if (!b) return;
  b.hidden = !S || !S.receivers.length; b.classList.toggle("go", !AC.live);
  put(b, AC.live ? "Stop watching live" : "Watch live"); b.title = AC.live ? "Go back to sweeping the other bands" : "The receiver stays on 1090 MHz while this is open; its other bands wait";
}
async function acStatus(){ try { AC.st = await j("/api/aircraft"); AC.home = AC.st.home; AC.live = AC.st.live; if (AC.auto) acFit(); acHead(); acDraw(); if (AC.live) acKeep(); } catch(e) {} }

// ---------- live: the receiver stays on 1090 MHz while this page asks for it ----------
const acMsg = t => { const m = AC.el.querySelector(".acmsg"); m.textContent = t || ""; m.classList.toggle("bad", !!t); };
async function acLive(on){
  acMsg("");
  try {
    if (on) { AC.live = await postJSON("/api/audio/start", {mode: "aircraft"}); acKeep(); }
    else { const id = AC.live && AC.live.id; clearInterval(AC.timer); AC.timer = null; AC.live = null; await postJSON("/api/audio/stop", {id}); }
  } catch(e) { acMsg("Couldn't start: " + e.message); }
  acHead();
}
function acKeep(){
  clearInterval(AC.timer);
  AC.timer = setInterval(async () => {
    if (document.hidden || !AC.el || !AC.el.isConnected || !AC.el.offsetParent) return;        // not looking any more: the session runs out by itself
    const L = AC.live; if (!L) return;
    let r; try { r = await postJSON("/api/audio/keep", {id: L.id}); } catch(e) { return; }
    if (!AC.live || AC.live.id !== L.id) return;                  // stopped, or started anew, while asking
    if (!r.active || !r.request || r.request.id !== L.id) { clearInterval(AC.timer); AC.timer = null; AC.live = null; acHead(); return; }
    if (typeof refreshDecoded === "function") refreshDecoded();
  }, 5000);
}

// ---------- the map ----------
const acK = () => AC.view.k, acX = lon => AC.cv.clientWidth / 2 + (((lon - AC.view.x + 540) % 360 + 360) % 360 - 180) * acK(), acY = my => AC.cv.clientHeight / 2 - (my - AC.view.y) * acK();
function acFit(){
  const w = AC.cv ? AC.cv.clientWidth : 0, h = AC.cv ? AC.cv.clientHeight : 0; if (!w || !h) return;
  const near = AC.items.filter(a => a.lat != null && (nowS() - acPos(a) < AC_NOW || !AC.items.some(b => b.lat != null && nowS() - acPos(b) < AC_NOW))).map(a => [a.lat, a.lon]);
  const P = AC.home ? [...near, AC.home] : near; if (!P.length) { AC.view = AC.view || {x: -98, y: merc(39), k: w / 62}; return; }
  const c = AC.home || P[0], X = P.map(p => ((p[1] - c[1] + 540) % 360 + 360) % 360 - 180), Y = P.map(p => merc(p[0]));
  const x0 = Math.min(...X), x1 = Math.max(...X), y0 = Math.min(...Y), y1 = Math.max(...Y);
  AC.view = {x: c[1] + (x0 + x1) / 2, y: (y0 + y1) / 2, k: clamp(Math.min((w - 110) / Math.max(x1 - x0, 1.2), (h - 80) / Math.max(y1 - y0, .9)), 2, 4000)};
}
function acDraw(){
  const cv = AC.cv; if (!cv || !cv.clientWidth) return; if (!AC.view) acFit(); if (!AC.view) return;
  const w = cv.clientWidth, h = cv.clientHeight, r = devicePixelRatio || 1; if (cv.width !== Math.round(w * r) || cv.height !== Math.round(h * r)) { cv.width = Math.round(w * r); cv.height = Math.round(h * r); }
  const g = cv.getContext("2d"); g.setTransform(r, 0, 0, r, 0, 0); g.fillStyle = css("--well"); g.fillRect(0, 0, w, h);
  const V = AC.view, half = w / 2 / V.k, tall = h / 2 / V.k, G = AC.geo || {}, now = nowS(); g.lineJoin = g.lineCap = "round";
  const layer = (L, col, lw, dash = []) => {
    if (!L) return; g.strokeStyle = col; g.lineWidth = lw; g.setLineDash(dash); g.beginPath();
    for (const l of L) {
      if (l.y1 < V.y - tall || l.y0 > V.y + tall) continue;
      for (const o of [-360, 0, 360]) {
        if (l.x1 + o < V.x - half || l.x0 + o > V.x + half) continue;
        for (let i = 0; i < l.p.length; i += 2) { const x = w / 2 + (l.p[i] + o - V.x) * V.k, y = h / 2 - (l.p[i + 1] - V.y) * V.k; i ? g.lineTo(x, y) : g.moveTo(x, y); }
      }
    }
    g.stroke(); g.setLineDash([]);
  };
  const soft = isDark() ? "#3a4252" : "#c3cad4", hard = isDark() ? "#5b6a83" : "#8d9bb0";
  if (V.k > 9) layer(G.states, soft, 1, [4, 3]); layer(G.lakes, isDark() ? "#2f4a6b" : "#a9c4e4", 1); layer(G.countries, hard, 1.2); layer(G.coast, hard, 1.2);
  g.font = "11px system-ui,sans-serif"; g.textBaseline = "middle"; const taken = [];
  const free = (x, y, a, b) => { if (taken.some(t => x < t[0] + t[2] && x + a > t[0] && y < t[1] + t[3] && y + b > t[1])) return false; taken.push([x, y, a, b]); return true; };
  if (AC.home) {                                             // rings at round distances around the scanner
    const hx = acX(AC.home[1]), hy = acY(merc(AC.home[0])), nm = V.k / 60 / Math.cos(AC.home[0] * Math.PI / 180), s = [5, 10, 25, 50, 100, 200, 500].find(v => v * nm > 70) || 1000;
    g.strokeStyle = css("--accent"); g.fillStyle = css("--muted"); g.lineWidth = 1; g.globalAlpha = .35;
    for (let i = 1; i <= 4; i++) { g.beginPath(); g.arc(hx, hy, i * s * nm, 0, 7); g.stroke(); }
    g.globalAlpha = 1; g.textAlign = "center"; for (let i = 1; i <= 4; i++) g.fillText(`${i * s} NM`, hx, hy + i * s * nm - 8);
    g.fillStyle = css("--accent"); g.beginPath(); g.arc(hx, hy, 4.5, 0, 7); g.fill(); g.strokeStyle = css("--panel"); g.lineWidth = 1.5; g.stroke();
  }
  // aircraft: first the paths, then the symbols, then as many labels as fit
  AC.hits = []; const P = AC.items.filter(a => a.lat != null).sort((a, b) => acPos(a) - acPos(b));
  for (const a of P) {
    const t = a.trail || []; if (t.length < 2) continue; g.strokeStyle = acCol(acFt(a)); g.lineWidth = AC.sel === a.id ? 2.4 : 1.4; g.globalAlpha = AC.sel === a.id ? .95 : now - acPos(a) < AC_NOW ? .5 : .18; g.beginPath();
    t.forEach((p, i) => { const x = acX(p[2]), y = acY(merc(p[1])); i && p[0] - t[i - 1][0] < 300 ? g.lineTo(x, y) : g.moveTo(x, y); }); g.stroke();
  }
  for (const a of P) {
    const x = acX(a.lon), y = acY(merc(a.lat)), d = a.data || {}, on = now - acPos(a) < AC_NOW, dir = d.track ?? d.heading; if (x < -20 || y < -20 || x > w + 20 || y > h + 20) continue;
    AC.hits.push([x, y, a]); g.save(); g.translate(x, y); g.globalAlpha = on ? 1 : .35; g.fillStyle = d.emergency ? css("--bad") : acCol(acFt(a)); g.strokeStyle = css("--panel"); g.lineWidth = 1.5;
    if (AC.sel === a.id || d.emergency) { g.save(); g.strokeStyle = d.emergency ? css("--bad") : css("--ink"); g.beginPath(); g.arc(0, 0, 14, 0, 7); g.stroke(); g.restore(); }
    g.beginPath(); if (dir == null) g.arc(0, 0, 5, 0, 7); else { g.rotate(dir * Math.PI / 180); for (const [i, q] of [[0, -10], [1.6, -7], [1.6, -2.5], [9, 3], [9, 5], [1.6, 2.5], [1.2, 7], [4, 9.5], [4, 11], [0, 10], [-4, 11], [-4, 9.5], [-1.2, 7], [-1.6, 2.5], [-9, 5], [-9, 3], [-1.6, -2.5], [-1.6, -7]].entries()) i ? g.lineTo(...q) : g.moveTo(...q); }
    g.closePath(); g.stroke(); g.fill(); g.restore(); taken.push([x - 10, y - 10, 20, 20]);
  }
  g.textAlign = "left"; g.globalAlpha = 1;
  for (const a of P.slice().reverse().sort((p, q) => (q.id === AC.sel) - (p.id === AC.sel))) {
    if (now - acPos(a) >= AC_NOW && a.id !== AC.sel) continue; const x = acX(a.lon) + 15, y = acY(merc(a.lat)), ft = acFt(a), s = ft == null ? "" : a.data.on_ground ? "ground" : ft.toLocaleString() + " ft";
    g.font = "600 11.5px system-ui,sans-serif"; const tw = Math.max(g.measureText(a.title).width, 48); if (!free(x, y - 13, tw, 27) && a.id !== AC.sel) continue;
    g.lineWidth = 3; g.strokeStyle = css("--well"); g.fillStyle = css("--ink"); g.strokeText(a.title, x, y - 6); g.fillText(a.title, x, y - 6); g.font = "11px system-ui,sans-serif"; g.fillStyle = css("--muted"); g.strokeText(s, x, y + 7); g.fillText(s, x, y + 7);
  }
  if (G.airports && V.k > 22) for (const [code, la, lo, big] of G.airports) {
    if (!big && V.k < 90) continue; const x = acX(lo), y = acY(merc(la)); if (x < 0 || y < 0 || x > w || y > h || !free(x - 4, y - 7, 32, 14)) continue;
    g.strokeStyle = g.fillStyle = css("--muted"); g.lineWidth = 1.2; g.beginPath(); g.arc(x, y, 2.6, 0, 7); g.stroke(); g.font = "10.5px system-ui,sans-serif"; g.fillText(code, x + 6, y);
  }
  acCard();
}
function acCard(){
  const c = AC.el.querySelector(".accard"), a = AC.items.find(x => x.id === AC.sel); c.hidden = !a; if (!a) return;
  const D = AC.home && a.lat != null ? acDist(AC.home, [a.lat, a.lon]) : null, F = {...(a.fields || {})}; delete F.Position; delete F.Messages;
  put(c, `<div class="ach"><b>${esc(a.title)}</b><button class="ibtn" data-acx aria-label="Close">${icon("x")}</button></div><dl>` +
    Object.entries(F).filter(([k]) => k !== "Callsign").map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join("") + (D ? `<dt>From here</dt><dd>${D[0].toFixed(D[0] < 10 ? 1 : 0)} NM ${compass(D[1])}</dd>` : "") + `<dt>Heard</dt><dd>${agoT(a.last)}</dd></dl>`);
}
function acWire(el){
  const cv = AC.cv, at = e => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const zoom = (x, y, f) => { const V = AC.view, w = cv.clientWidth, h = cv.clientHeight, gx = V.x + (x - w / 2) / V.k, gy = V.y - (y - h / 2) / V.k, k = clamp(V.k * f, w / 360, 6000); AC.view = {k, x: gx - (x - w / 2) / k, y: gy + (y - h / 2) / k}; AC.auto = false; acDraw(); };
  const pts = new Map();
  cv.addEventListener("wheel", e => { e.preventDefault(); zoom(...at(e), Math.exp(-e.deltaY * (e.ctrlKey ? .01 : .0016))); }, {passive: false});
  cv.addEventListener("pointerdown", e => { cv.setPointerCapture(e.pointerId); pts.set(e.pointerId, at(e)); AC.drag = {moved: false}; });
  cv.addEventListener("pointermove", e => {
    const p = pts.get(e.pointerId), q = at(e); if (!p) { cv.style.cursor = AC.hits.some(([x, y]) => Math.hypot(x - q[0], y - q[1]) < 14) ? "pointer" : "grab"; return; }
    if (pts.size === 2) { const o = [...pts].find(([i]) => i !== e.pointerId)[1], d0 = Math.hypot(p[0] - o[0], p[1] - o[1]), d1 = Math.hypot(q[0] - o[0], q[1] - o[1]); pts.set(e.pointerId, q); AC.drag.moved = true; if (d0 > 10) zoom(o[0], o[1], d1 / d0); return; }
    if (!AC.drag.moved && Math.hypot(q[0] - p[0], q[1] - p[1]) < 4) return;
    AC.drag.moved = true; AC.auto = false; AC.view.x -= (q[0] - p[0]) / AC.view.k; AC.view.y += (q[1] - p[1]) / AC.view.k; pts.set(e.pointerId, q); acDraw();
  });
  cv.addEventListener("pointerup", e => {
    pts.delete(e.pointerId); if (AC.drag && AC.drag.moved) return; const q = at(e);
    const n = AC.hits.map(([x, y, a]) => [Math.hypot(x - q[0], y - q[1]), a]).sort((a, b) => a[0] - b[0])[0]; AC.sel = n && n[0] < 18 ? n[1].id : null; acDraw();
  });
  cv.addEventListener("pointercancel", e => pts.delete(e.pointerId));
  cv.addEventListener("keydown", e => { const c = [cv.clientWidth / 2, cv.clientHeight / 2]; if (e.key === "+" || e.key === "=") zoom(...c, 1.4); else if (e.key === "-") zoom(...c, 1 / 1.4); else return; e.preventDefault(); });
  el.addEventListener("click", e => { if (e.target.closest("[data-acx]")) { AC.sel = null; acDraw(); } if (e.target.closest("#ac-fit")) { AC.auto = true; acFit(); acDraw(); } if (e.target.closest("#ac-live")) acLive(!AC.live); });
}
