// The spectrum and waterfall. Both share one frequency axis and are drawn on two stacked canvases: c-base holds the
// picture, c-over everything that moves over it (crosshair, signal outlines, event tags, selections).
// The waterfall is decoded once into an off-screen texture, one pixel row per step of time. Scrolling and zooming then
// draw that texture at another offset, a single drawImage per frame, however much history is loaded.

const cBase = $("#c-base"), cOver = $("#c-over"), gB = cBase.getContext("2d"), gO = cOver.getContext("2d");
const GUT = 56, RPAD = 10, AXIS = 24;                        // time/level gutter, right margin, frequency axis strip
let G = null;                                                // geometry: {w, h, x0, x1, sy0, sy1, wy0, wy1}
let SPLIT = clamp(+store.get("split", 0.28) || 0.28, 0.12, 0.7);
let KIND = store.get("kind", "max") === "mean" ? "mean" : "max", SHOWBOX = store.get("boxes", "1") !== "0";
let ZOOM = store.json("zoom", {});

// ---------- geometry and scales ----------
function layout(){
  const box = $("#plot"), w = box.clientWidth, h = box.clientHeight; if (!w || !h) return;
  const dpr = Math.min(window.devicePixelRatio || 1, 2.5), sh = Math.round((h - AXIS) * SPLIT);
  for (const c of [cBase, cOver]) { const W = Math.round(w * dpr), H = Math.round(h * dpr); if (c.width !== W || c.height !== H) { c.width = W; c.height = H; } }
  gB.setTransform(dpr, 0, 0, dpr, 0, 0); gO.setTransform(dpr, 0, 0, dpr, 0, 0);
  G = {w, h, dpr, x0: GUT, x1: w - RPAD, sy0: 6, sy1: sh, wy0: sh + AXIS, wy1: h - 2};
  $("#split").style.top = sh + "px";
  draw();
}
function fullWin(b){ const B = bandOf(b); return B ? [B.f_lo, B.f_lo + B.step * (B.n - 1)] : [0, 1]; }
function fWin(){                                             // the frequencies on screen
  const full = fullWin(BAND), z = ZOOM[BAND];
  return z && z[1] > z[0] && z[0] >= full[0] - 1e-6 && z[1] <= full[1] + 1e-6 ? z : full;
}
const zoomed = () => fWin() !== undefined && !!ZOOM[BAND] && fWin() === ZOOM[BAND];
const X = f => { const [a, b] = fWin(); return G.x0 + (f - a) / (b - a) * (G.x1 - G.x0); };
const Fq = x => { const [a, b] = fWin(); return a + (clamp(x, G.x0, G.x1) - G.x0) / (G.x1 - G.x0) * (b - a); };
const Yt = t => { const [a, b] = win(); return G.wy0 + (b - t) / (b - a) * (G.wy1 - G.wy0); };
const Ty = y => { const [a, b] = win(); return b - (clamp(y, G.wy0, G.wy1) - G.wy0) / (G.wy1 - G.wy0) * (b - a); };
const fDp = () => { const B = bandOf(BAND), [a, b] = fWin(); return b - a < 2 ? 4 : B.step < 0.1 || b - a < 20 ? 3 : 1; };

let dirty = 0, raf = 0;
const later = bits => { dirty |= bits; if (!raf) raf = requestAnimationFrame(frame); };
const draw = () => later(3), drawOver = () => later(2);
function frame(){
  raf = 0; const d = dirty; dirty = 0; if (!G || VIEW !== "charts") return;
  if (d & 1) drawBase();
  if (d & 2) drawOverlay();
}

// ---------- the waterfall texture ----------
const STOPS = [[0, [12,16,40]], [.25, [38,70,140]], [.5, [32,150,140]], [.72, [170,200,60]], [.88, [250,190,40]], [1, [255,250,220]]];   // dark blue, teal, yellow, white
function ramp(x){
  x = clamp(x, 0, 1);
  for (let i = 1; i < STOPS.length; i++) if (x <= STOPS[i][0]) {
    const [a, ca] = STOPS[i - 1], [b, cb] = STOPS[i], t = (x - a) / (b - a);
    return ca.map((v, k) => Math.round(v + (cb[k] - v) * t));
  }
  return STOPS.at(-1)[1];
}
const RAMP32 = Uint32Array.from({length: 256}, (_, i) => { const [r, g, b] = ramp(i / 255); return (255 << 24 | b << 16 | g << 8 | r) >>> 0; });
let T = null;                                                // the texture on screen
const TEX = new Map();                                       // recently shown bands, so going back is instant
const binS = () => SPAN / clamp(Math.round((G ? G.wy1 - G.wy0 : 500) / 100) * 100, 200, 900);   // seconds per texture row
const texKey = () => { const c = crop(); return [BAND, KIND, binS().toFixed(4), c ? c.map(f => f.toFixed(3)).join("-") : "full"].join("|"); };
// Zoomed far into a wide band: ask only for those frequencies, at full resolution. The crop moves in steps, so small
// changes of the zoom reuse what is loaded.
function crop(){
  const B = bandOf(BAND); if (!B || !zoomed()) return null;
  const [a, b] = fWin(), px = G.x1 - G.x0, full = fullWin(BAND);
  if (B.n <= px * 1.2 || (b - a) > (full[1] - full[0]) * 0.6) return null;
  const q = 2 ** Math.ceil(Math.log2(b - a)) / 2, lo = Math.max(full[0], Math.floor(a / q - 1) * q), hi = Math.min(full[1], Math.ceil(b / q + 1) * q);
  return [lo, hi];
}
function newTex(){
  const bw = binS(), [a, b] = win(), m = SPAN * (SPAN > 90000 ? .3 : 1);
  return {key: texKey(), band: BAND, kind: KIND, bw, b0: Math.floor((a - m) / bw), H: Math.ceil((b - a + 2 * m) / bw), W: 0, asked: 0, crop: crop(), data: null, lo: 0, hi: 60, gap: 4};
}
function alloc(X_, W){ X_.W = W; X_.data = new Uint8Array(X_.H * W).fill(255); X_.has = new Uint8Array(X_.H); X_.got = new Uint8Array(X_.H);
  X_.cv = document.createElement("canvas"); X_.cv.width = W; X_.cv.height = X_.H; X_.g = X_.cv.getContext("2d"); }
// Move the texture's time range so the view has history on both sides again, keeping the rows both ranges share.
function rebase(X_){
  const [a, b] = win(), m = SPAN * (SPAN > 90000 ? .3 : 1), b0 = Math.floor((a - m) / X_.bw), H = Math.ceil((b - a + 2 * m) / X_.bw);
  const d = b0 - X_.b0; if (!X_.data) { X_.b0 = b0; X_.H = H; return; }
  const old = {data: X_.data, has: X_.has, got: X_.got, cv: X_.cv, H: X_.H}, W = X_.W;
  X_.b0 = b0; X_.H = H; alloc(X_, W);
  const from = Math.max(0, d), to = Math.min(old.H, d + H); if (to <= from) return;
  X_.data.set(old.data.subarray(from * W, to * W), (from - d) * W); X_.has.set(old.has.subarray(from, to), from - d); X_.got.set(old.got.subarray(from, to), from - d);
  X_.g.drawImage(old.cv, 0, (H + d) - old.H);                // row 0 of the canvas is the newest bin
}
let loading = null, loadErr = 0;
// Fetch whatever the view still lacks: first what's on screen, newest first, then the margins around it.
async function ensure(tail){
  if (!G || !META || !BAND || !bandOf(BAND) || VIEW !== "charts" && VIEW !== "signals") return;
  const key = texKey();
  let X_ = T && T.key === key ? T : TEX.get(key);
  if (!X_) X_ = newTex();
  if (X_ !== T && X_.data) { T = X_; draw(); }
  const [a, b] = win(), bin = t => Math.floor(t / X_.bw) - X_.b0, m = SPAN * (SPAN > 90000 ? .1 : .4);
  if (bin(a - m) < 0 && b - KEEP_S < a || bin(Math.min(b + (isLive() ? 0 : m), nowS() + X_.bw)) >= X_.H) { rebase(X_); if (X_ === T) draw(); }
  if (loading) { if (loading.key === key) return; loading.ctl.abort(); }
  const last = Math.min(X_.H - 1, bin(nowS())), va = clamp(bin(a), 0, last), vb = clamp(bin(b), 0, last);
  const got = X_.got || new Uint8Array(X_.H), most = Math.max(1, Math.ceil((BAND === "wifi" ? 6 : 24) * 3600 / X_.bw));
  const seek = (hi, lo) => { let e = hi; while (e >= lo && got[e]) e--; if (e < lo) return null; let s = e; while (s > lo && !got[s - 1] && e - s < most) s--; return [s, e + 1]; };
  const seekUp = (lo, hi) => { let s = lo; while (s <= hi && got[s]) s++; if (s > hi) return null; let e = s + 1; while (e <= hi && !got[e] && e - s < most) e++; return [s, e]; };
  let r = seek(vb, va);
  // the newest rows are still filling: once asked for they are left to the timer, and what's older on screen comes next
  if (r && !tail && r[0] > last - 2 - Math.ceil(3 / X_.bw) && X_.b0 + r[0] < X_.asked) r = seek(r[0] - 1, va);
  if (!r) r = seek(va - 1, Math.max(0, bin(a - m), bin(nowS() - KEEP_S))) || (vb < last ? seekUp(vb + 1, Math.min(last, bin(b + m))) : null);
  if (!r) { $("#plot").classList.remove("loading"); return; }
  const base = X_.b0, ctl = new AbortController(), me = loading = {key, ctl}, now = nowS(), t0 = (X_.b0 + r[0]) * X_.bw, t1 = (X_.b0 + r[1]) * X_.bw;
  if (r[1] - r[0] > 20) $("#plot").classList.add("loading");
  try {
    const cols = clamp(Math.round((G.x1 - G.x0) * Math.min(G.dpr, 1.5)), 300, 1600);
    const res = await fetch(`/api/waterfall?band=${X_.band}&t0=${t0.toFixed(3)}&t1=${t1.toFixed(3)}&rows=${r[1] - r[0]}&kind=${X_.kind}&cols=${cols}` + (X_.crop ? `&f0=${X_.crop[0]}&f1=${X_.crop[1]}` : ""), {signal: ctl.signal});
    if (!res.ok) throw new Error(res.status);
    const D = await res.json(); if (loading !== me) return;
    r = r.map(b => b + base - X_.b0);                        // panning meanwhile may have moved the texture
    loadErr = 0; X_.asked = Math.max(X_.asked, X_.b0 + r[1]); take(X_, D, r, t0, now);
    if (texKey() === key) { if (T !== X_) T = X_; TEX.delete(key); TEX.set(key, X_); while (TEX.size > 6) TEX.delete(TEX.keys().next().value); }
    if (!isLive()) viewSpec(); showEmpty(); draw();
    loading = null; setTimeout(ensure, 0);
  } catch(e) {
    if (loading === me) { loading = null; if (e.name !== "AbortError") { console.error(e); setTimeout(ensure, Math.min(30000, 1500 * 2 ** loadErr++)); } else setTimeout(ensure, 0); }
  }
}
function take(X_, D, [b0, b1], t0, now){
  const rows = D.rows.map(q => [Math.round((q[0] - t0) / X_.bw) + b0, unpack(q[2])]).filter(q => q[0] >= 0 && q[0] < X_.H);
  const W = rows.length ? rows[0][1].length : X_.W || 1;
  const first = !X_.data || X_.W !== W && rows.length; if (first) alloc(X_, W);
  if (D.step) { X_.f_lo = D.f_lo; X_.step = D.step; } else if (!X_.step || first) { const B = bandOf(X_.band); X_.f_lo = B.f_lo; X_.step = B.step; }
  for (const [b, v] of rows) if (v.length === W) { X_.data.set(v, b * W); X_.has[b] = 1; }
  for (let b = Math.max(0, b0); b < Math.min(b1, X_.H); b++) if ((X_.b0 + b + 1) * X_.bw < now - 3) X_.got[b] = 1;     // rows still filling are asked for again
  if (!rows.length) return paint(X_, b0, b1);
  // rows further apart than this are an outage, not just a band swept now and then or a receiver that pauses its sweeps to listen
  const at = []; for (let b = 0; b < X_.H; b++) if (X_.has[b]) at.push(b);
  const d = at.slice(1).map((b, i) => b - at[i]).sort((p, q) => p - q);
  const gap = Math.max((d[d.length >> 1] || 1) * 3, Math.ceil((d[Math.floor(d.length * .9)] || 1) * 1.5), Math.ceil(SPAN / X_.bw / 150)), regap = gap !== X_.gap; X_.gap = gap;
  if (levels(X_) || regap || first) paint(X_, 0, X_.H); else paint(X_, b0 - gap, b1 + gap);
}
// Colour scale from the 2nd to the 99.8th percentile. Kept while it still fits, so the picture doesn't pulse.
function levels(X_){
  const h = new Uint32Array(256); let n = 0;
  for (let i = 0, D = X_.data, s = D.length > 4e6 ? 3 : 1; i < D.length; i += s) if (D[i] !== 255) { h[D[i]]++; n++; }
  const pc = p => { let k = 0, c = 0; while (k < 254 && (c += h[k]) < n * p) k++; return k; };
  const lo = pc(.02), hi = Math.max(pc(.998), lo + 24);
  if (X_.lut && Math.abs(lo - X_.lo) < 6 && Math.abs(hi - X_.hi) < 14) return false;
  X_.lo = lo; X_.hi = hi; X_.lut = Uint32Array.from({length: 256}, (_, q) => q === 255 ? 0 : RAMP32[clamp(Math.round((q - lo) / (hi - lo) * 255), 0, 255)]);
  return true;
}
function paint(X_, b0, b1){
  if (!X_.lut) return;
  b0 = Math.max(0, b0); b1 = Math.min(X_.H, b1); const n = b1 - b0, W = X_.W; if (n <= 0) return;
  const im = X_.g.createImageData(W, n), px = new Uint32Array(im.data.buffer), lim = Math.floor(nowS() / X_.bw) - X_.b0;
  let src = -1, next = -1; for (let b = b0; b >= 0; b--) if (X_.has[b]) { src = b; break; }
  for (let b = b0; b < b1; b++) {
    if (X_.has[b]) src = b;
    if (src < 0 || b > lim) continue;
    if (src !== b) {                                         // no sweep in this step: the last one stands until the next, unless that's an outage
      if (next <= src) { next = src + 1; while (next < X_.H && !X_.has[next] && next - src <= X_.gap) next++; }
      if (next - src > X_.gap) continue;
    }
    const o = (b1 - 1 - b) * W, s = src * W; for (let i = 0; i < W; i++) px[o + i] = X_.lut[X_.data[s + i]];
  }
  X_.g.putImageData(im, 0, X_.H - b1);
}
function rowAt(t){                                           // the sweep shown at time t, as {bin, v: values}
  if (!T || !T.data || T.band !== BAND) return null;
  let b = Math.floor(t / T.bw) - T.b0; if (b < 0 || b >= T.H) return null;
  for (let k = 0; k <= T.gap; k++, b--) if (b >= 0 && T.has[b]) return {bin: b, t: (T.b0 + b) * T.bw, v: T.data.subarray(b * T.W, (b + 1) * T.W)};
  return null;
}

// ---------- the spectrum ----------
const LATEST = {}; let HOVSPEC = null, VSPEC = null, YR = {};
// Looking at the past with the mouse elsewhere: the peak of everything in view
function viewSpec(){
  VSPEC = null; if (!T || !T.data || T.band !== BAND) return;
  const [a, b] = win(), s = Math.max(0, Math.floor(a / T.bw) - T.b0), e = Math.min(T.H, Math.ceil(b / T.bw) - T.b0), W = T.W, mx = new Uint8Array(W), sum = new Float32Array(W), n = new Uint32Array(W);
  for (let r = s; r < e; r++) if (T.has[r]) for (let i = 0, o = r * W; i < W; i++) { const q = T.data[o + i]; if (q !== 255) { if (q > mx[i]) mx[i] = q; sum[i] += q; n[i]++; } }
  VSPEC = {f_lo: T.f_lo, step: T.step, max: Float32Array.from(mx, (q, i) => n[i] ? q / 2 : NaN), mean: sum.map((q, i) => n[i] ? q / n[i] / 2 : NaN)};
}
function specNow(){
  if (HOVSPEC) return HOVSPEC;
  if (!isLive()) return VSPEC;
  return LATEST[BAND] || null;
}
function parseSpec(L, B){ return L && L.mean_avg ? {f_lo: B.f_lo, step: B.step, mean: dec(L.mean_avg), max: dec(L.max_hold)} : null; }
function columns(arr, S, how){                               // values per pixel column: strongest for the peak line, mean for the average
  const [a, b] = fWin(), px = Math.round(G.x1 - G.x0), i0 = Math.max(0, Math.floor((a - S.f_lo) / S.step)), i1 = Math.min(arr.length - 1, Math.ceil((b - S.f_lo) / S.step));
  const out = [];
  if (i1 - i0 < px * 1.5) { for (let i = i0; i <= i1; i++) out.push([X(S.f_lo + i * S.step), arr[i]]); return out; }
  const acc = new Float32Array(px + 1).fill(how === "max" ? -Infinity : 0), n = new Uint16Array(px + 1);
  for (let i = i0; i <= i1; i++) { const v = arr[i]; if (v !== v) continue; const c = clamp(Math.round(X(S.f_lo + i * S.step) - G.x0), 0, px); n[c]++; if (how === "max") { if (v > acc[c]) acc[c] = v; } else acc[c] += v; }
  for (let c = 0; c <= px; c++) if (n[c]) out.push([G.x0 + c, how === "max" ? acc[c] : acc[c] / n[c]]);
  return out;
}
let YS = null;                                               // {lo, hi} of the level axis on screen
function drawBase(){
  const g = gB, B = bandOf(BAND); g.clearRect(0, 0, G.w, G.h);
  const {x0, x1, sy0, sy1, wy0, wy1} = G;
  g.fillStyle = css("--well"); g.fillRect(x0, sy0, x1 - x0, sy1 - sy0); g.fillStyle = css("--gap"); g.fillRect(x0, wy0, x1 - x0, wy1 - wy0);
  if (!B) return;
  const S = specNow(); YS = null;
  if (S && S.max) {
    const mx = columns(S.max, S, "max"), mn = S.mean ? columns(S.mean, S, "mean") : null;
    let lo = Infinity, hi = -Infinity; for (const [, v] of mx) if (v > hi) hi = v; for (const [, v] of mn || mx) if (v < lo) lo = v;
    if (hi > -Infinity) {
      // the level axis only moves when the trace leaves it or sits well inside it
      const key = BAND + (zoomed() ? "z" + fWin() : ""), want = [Math.floor(lo / 5) * 5 - 5, Math.ceil(hi / 5) * 5 + 5], cur = YR.key === key ? YR : null;
      if (!cur || lo < cur.lo || hi > cur.hi || !HOVSPEC && cur.hi - cur.lo > want[1] - want[0] + 25) YR = {key, lo: cur && !(cur.hi - cur.lo > want[1] - want[0] + 25) ? Math.min(cur.lo, want[0]) : want[0], hi: cur && !(cur.hi - cur.lo > want[1] - want[0] + 25) ? Math.max(cur.hi, want[1]) : want[1]};
      YS = {lo: YR.lo, hi: YR.hi}; const Y = v => sy1 - (v - YS.lo) / (YS.hi - YS.lo) * (sy1 - sy0), off = dbmOff(BAND) || 0;
      g.save(); g.beginPath(); g.rect(x0, sy0, x1 - x0, sy1 - sy0); g.clip();
      for (const m of marksFor(BAND)) { g.fillStyle = rgba(m.color, .09); g.fillRect(X(m.lo), sy0, X(m.hi) - X(m.lo), sy1 - sy0); }
      g.strokeStyle = css("--grid"); g.lineWidth = 1; g.beginPath();
      const step = (YS.hi - YS.lo) / ((sy1 - sy0) / 28) > 10 ? 20 : 10, ticks = []; for (let v = Math.ceil((YS.lo + off) / step) * step; v <= YS.hi + off; v += step) { const y = Math.round(Y(v - off)) + .5; ticks.push([v, y]); g.moveTo(x0, y); g.lineTo(x1, y); }
      g.stroke();
      if (BAND === "wifi5") gridUnii(g, sy0, sy1, true);
      const line = pts => { g.beginPath(); pts.forEach(([x, v], i) => i && v === v ? g.lineTo(x, Y(v)) : g.moveTo(x, Y(v === v ? v : YS.lo))); };
      if (mx.length > 1) { line(mx); g.lineTo(mx.at(-1)[0], sy1); g.lineTo(mx[0][0], sy1); g.closePath(); const gr = g.createLinearGradient(0, sy0, 0, sy1); gr.addColorStop(0, css("--peakfill")); gr.addColorStop(1, "transparent"); g.fillStyle = gr; g.fill(); }
      g.lineJoin = "round"; g.strokeStyle = css("--peak"); g.lineWidth = 1.2; line(mx); g.stroke();
      if (mn) { g.strokeStyle = css("--mean"); g.lineWidth = 1.7; line(mn); g.stroke(); }
      g.restore();
      g.fillStyle = css("--muted"); g.font = "11px system-ui"; g.textAlign = "right"; for (const [v, y] of ticks) if (y > sy0 + 6) g.fillText(v, x0 - 7, y + 4);
      g.textAlign = "left"; g.fillText(dbmOff(BAND) == null ? "dB" : "dBm", 4, sy0 + 10);
    }
  }
  // frequency axis
  { const [a, b] = fWin(), most = Math.max(3, Math.floor((x1 - x0) / 74)), raw = (b - a) / most, p = 10 ** Math.floor(Math.log10(raw)), tick = [1, 2, 2.5, 5, 10].map(k => k * p).find(t => t >= raw), dp = Math.max(0, -Math.floor(Math.log10(tick) + 1e-9) + (String(tick / p).includes(".") ? 1 : 0));
    g.fillStyle = css("--muted"); g.font = "11px system-ui"; g.strokeStyle = css("--line"); g.textAlign = "center"; g.beginPath();
    for (let k = Math.ceil(a / tick - 1e-6); k * tick <= b + 1e-9; k++) { const x = X(k * tick), t = (k * tick).toFixed(dp); g.moveTo(x, sy1); g.lineTo(x, sy1 + 4); g.moveTo(x, wy0); g.lineTo(x, wy0 - 3); if (x > x0 + 14 && x < x1 - 14) g.fillText(t, x, sy1 + 16); }
    g.stroke(); g.textAlign = "left"; g.fillText("MHz", 4, sy1 + 16); }
  // waterfall
  if (T && T.data && T.band === BAND) {
    const [a, b] = win(), [fa, fb] = fWin(), sx = (fa - (T.f_lo - T.step / 2)) / T.step, sw = (fb - fa) / T.step, top = (T.b0 + T.H) * T.bw, sy = (top - b) / T.bw, sh = (b - a) / T.bw;
    g.save(); g.beginPath(); g.rect(x0, wy0, x1 - x0, wy1 - wy0); g.clip();
    g.imageSmoothingEnabled = sh > (wy1 - wy0) * G.dpr * 1.2 || sw > (x1 - x0) * G.dpr * 1.2;
    // drawn whole and clipped: browsers round a fractional source rectangle, which would make slow scrolling jitter
    const kx = (x1 - x0) / sw, ky = (wy1 - wy0) / sh; g.drawImage(T.cv, x0 - sx * kx, wy0 - sy * ky, T.W * kx, T.H * ky);
    g.restore();
  }
  timeAxis(g);
}
function timeAxis(g){
  const [a, b] = win(), span = b - a, most = Math.max(2, (G.wy1 - G.wy0) / 46), step = [10, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400].find(s => span / s <= most) || 86400, tz = new Date(b * 1000).getTimezoneOffset() * 60;
  g.fillStyle = css("--muted"); g.strokeStyle = css("--line"); g.font = "11px system-ui"; g.textAlign = "right"; g.beginPath();
  for (let t = Math.ceil((a - tz) / step) * step + tz; t <= b; t += step) {
    const y = Yt(t); g.moveTo(G.x0 - 4, y); g.lineTo(G.x0, y); if (y < G.wy0 + 22 && isLive() || y > G.wy1 - 4 || y < G.wy0 + 4) continue;
    const d = new Date(t * 1000), mid = !d.getHours() && !d.getMinutes();
    g.fillText(mid ? d.toLocaleDateString([], {weekday: "short", day: "numeric"}) : d.toLocaleTimeString([], {...hm, second: step < 60 ? "2-digit" : undefined}), G.x0 - 7, y + 4);
  }
  g.stroke();
  if (isLive()) { g.fillStyle = css("--live"); g.font = "600 11px system-ui"; g.fillText("now", G.x0 - 7, G.wy0 + 9); }
}

// ---------- what lies over the picture ----------
let HOV = null, SEL = null, TSEL = null, PIN = null, HILITE = null, HITS = {tags: [], boxes: [], events: []}, TAGS = [];
let QUIET = [], PILINK = {now: null, before: null, events: []}, EVENTS = [], EVRECENT = [], EVEDIT = null, TL = {}, CLS = {};
const boxKey = d => `${d.kind}|${d.label}|${Math.round(d.lo)}|${Math.round(d.hi)}`;
const KIND_TAG = {ble_adv: "BLE", zigbee: "ZB", cw: "CW", dect: "DECT", unknown_burst: "?", wifi: "Wi-Fi", wifi_dsss: "11b", wideband: "WB", microwave: "MW", cell: "Cell", comb: "Comb", spur: "Spur", known: "•"};
const pill = (g, x, y, w, h, fill) => { g.fillStyle = fill; g.beginPath(); g.roundRect(x, y, w, h, h / 2); g.fill(); };
function drawOverlay(){
  const g = gO, {x0, x1, sy0, sy1, wy0, wy1} = G; g.clearRect(0, 0, G.w, G.h); if (!bandOf(BAND)) return;
  HITS = {tags: [], boxes: [], events: []};
  const [ta, tb] = win(), marks = marksFor(BAND);
  // channels: brackets on the spectrum, faint edges down the waterfall
  g.save(); g.beginPath(); g.rect(x0, sy0, x1 - x0, wy1 - sy0); g.clip();
  const ends = [];
  for (const m of marks) {
    const xa = X(m.lo), xb = X(m.hi); if (xb < x0 || xa > x1) continue;
    let row = ends.findIndex(e => e < xa - 2); if (row < 0) { row = ends.length; ends.push(0); } ends[row] = xb;
    g.strokeStyle = rgba(m.color, .5); g.lineWidth = 1; g.setLineDash([2, 5]); g.beginPath(); for (const x of [xa, xb]) { g.moveTo(x, wy0); g.lineTo(x, wy1); } g.stroke();
    const y = sy0 + 8 + row * 15; g.strokeStyle = m.color; g.lineWidth = 2; g.setLineDash(m.dashed ? [4, 3] : []);
    g.beginPath(); g.moveTo(xa + 1, y + 4); g.lineTo(xa + 1, y); g.lineTo(xb - 1, y); g.lineTo(xb - 1, y + 4); g.stroke(); g.setLineDash([]);
    const s = m.mark || m.label, cx = (Math.max(xa, x0) + Math.min(xb, x1)) / 2; g.font = "600 11px system-ui"; g.textAlign = "center"; const w = g.measureText(s).width + 10;
    pill(g, cx - w / 2, y - 7, w, 14, m.color); g.fillStyle = inkOn(m.color); g.fillText(s, cx, y + 4);
  }
  if (BAND === "dect") gridDect(g);
  if (BAND === "wifi5") gridUnii(g, wy0, wy1, false);
  g.restore();
  // waterfall layer
  g.save(); g.beginPath(); g.rect(x0, wy0, x1 - x0, wy1 - wy0); g.clip();
  if (SHOWBOX) drawBoxes(g, ta, tb);
  for (const [a, b] of QUIET) for (const t of [a, b]) if (t > ta && t < tb) { g.strokeStyle = css("--accent"); g.setLineDash([6, 4]); g.lineWidth = 1; g.beginPath(); g.moveTo(x0, Yt(t)); g.lineTo(x1, Yt(t)); g.stroke(); g.setLineDash([]); }
  if (BAND === "wifi") drawPiEvents(g, ta, tb);
  drawEvents(g, ta, tb);
  drawStrikes(g, ta, tb);
  g.restore();
  for (const [a, b] of QUIET) if (b > ta && a < tb) { g.fillStyle = css("--accent"); const y = Yt(Math.min(b, tb)); g.fillRect(x0 - 3, y, 3, Math.max(2, Yt(Math.max(a, ta)) - y)); }
  drawTags(g);
  if (HILITE && HILITE.band === BAND) { const xa = X(HILITE.lo), xb = X(HILITE.hi), w = Math.max(4, xb - xa); g.save(); g.beginPath(); g.rect(x0, sy0, x1 - x0, wy1 - sy0); g.clip(); g.fillStyle = HILITE.color + "26"; g.strokeStyle = HILITE.color; g.lineWidth = 2; for (const [p, q] of [[sy0, sy1], [wy0, wy1]]) { g.fillRect(xa, p, w, q - p); g.strokeRect(xa, p + 1, w, q - p - 2); } g.restore(); }
  if (AIRF && AIRF.band === BAND) vline(g, X(AIRF.f), css("--accent"));
  if (SEL) {
    const a = Math.min(SEL.a, SEL.b), b = Math.max(SEL.a, SEL.b), xa = X(a), xb = X(b);
    g.fillStyle = "rgba(232,137,12,.2)"; g.fillRect(xa, sy0, Math.max(2, xb - xa), sy1 - sy0); g.fillRect(xa, wy0, Math.max(2, xb - xa), wy1 - wy0); vline(g, xa, "#e8890c"); vline(g, xb, "#e8890c");
    label(g, `${a.toFixed(fDp())}–${b.toFixed(fDp())} MHz`, (xa + xb) / 2, sy1 + 4, "#e8890c");
  }
  if (TSEL) {
    const a = Math.min(...TSEL), b = Math.max(...TSEL), ya = Yt(b), yb = Yt(a);
    g.fillStyle = "rgba(232,137,12,.22)"; g.fillRect(x0, ya, x1 - x0, Math.max(2, yb - ya)); g.strokeStyle = "#e8890c"; g.lineWidth = 2; g.beginPath(); g.moveTo(x0, ya); g.lineTo(x1, ya); g.moveTo(x0, yb); g.lineTo(x1, yb); g.stroke();
    label(g, `${fmtD(a)} – ${fmtT(b)}`, x0 + 90, ya + 3, "#e8890c");
  }
  if (HOV && !SEL && !TSEL) {
    if (HOV.x >= x0 && HOV.x <= x1) vline(g, HOV.x, css("--cross"));
    if (HOV.y >= wy0 && HOV.y <= wy1) { g.strokeStyle = css("--cross"); g.lineWidth = 1; g.beginPath(); g.moveTo(x0, HOV.y); g.lineTo(x1, HOV.y); g.stroke(); }
  }
}
const vline = (g, x, c) => { g.strokeStyle = c; g.lineWidth = 1; g.beginPath(); g.moveTo(x, G.sy0); g.lineTo(x, G.sy1); g.moveTo(x, G.wy0); g.lineTo(x, G.wy1); g.stroke(); };
function label(g, s, cx, y, fill){ g.font = "600 11px system-ui"; const w = g.measureText(s).width + 12; cx = clamp(cx, G.x0 + w / 2, G.x1 - w / 2); pill(g, cx - w / 2, y, w, 17, fill); g.fillStyle = "#111"; g.textAlign = "center"; g.fillText(s, cx, y + 12.5); }
function gridDect(g){
  g.font = "600 10px system-ui"; g.textAlign = "center";
  for (const c of DECT_CH) { const x = X(c.f), col = c.eu ? PAL.dect_eu : PAL.dect_us; g.strokeStyle = col; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x, G.sy1); g.lineTo(x, G.sy1 - 6); g.stroke(); g.fillStyle = col; g.fillText(c.lab, x, G.sy1 - 9); }
}
function gridUnii(g, y0, y1, labels){                        // 5 GHz: 20 MHz channels, DFS shaded, UNII sub-bands named
  const px = X(5200) - X(5180);
  for (const c of CH5) if (DFS5.has(c)) { g.fillStyle = "rgba(250,204,21,.06)"; g.fillRect(X(FC5(c) - 10), y0, px, y1 - y0); }
  g.strokeStyle = "rgba(128,140,160,.18)"; g.lineWidth = 1; g.beginPath(); for (const c of CH5) { const x = X(FC5(c) - 10); g.moveTo(x, y0); g.lineTo(x, y1); } g.stroke();
  if (!labels) return;
  g.textAlign = "center"; g.fillStyle = css("--muted"); g.font = "10px system-ui"; if (px >= 17) for (const c of CH5) g.fillText(c, X(FC5(c)), y1 - 17);
  g.font = "600 10px system-ui"; for (const [n, a, b] of UNII5) { const xa = Math.max(G.x0, X(FC5(a) - 10)), xb = Math.min(G.x1, X(FC5(b) + 10)); if (xb - xa > 60) { const t = n + (DFS5.has(a) ? " · DFS" : ""), x = (xa + xb) / 2; g.strokeStyle = css("--panel"); g.lineWidth = 4; g.lineJoin = "round"; g.strokeText(t, x, y1 - 5); g.fillText(t, x, y1 - 5); } }
}
// a signal that told us its name is tagged with it (a station's call sign), not with what kind of signal it is
const saysName = d => { const e = Array.isArray(d.decoded) && d.confidence === "decoded" && d.decoded[0]; if (!e) return ""; const s = d.label; return s.length > 16 ? s.slice(0, 15) + "…" : s; };
function drawBoxes(g, ta, tb){
  const L = TL[BAND], tags = []; if (!L) return;                                    // tags: where names are, so none covers another
  for (const d of L.boxes || []) {
    if (d.wide || d.hi - d.lo > 60 || d.t1 < ta || d.t0 > tb) continue;           // band-wide labels live in the list only
    const xa = X(d.lo), xb = X(d.hi); if (xb < G.x0 || xa > G.x1) continue;
    const ya = Yt(Math.min(d.t1, tb + SPAN)), yb = Yt(d.t0), on = PIN && PIN.key === boxKey(d), dim = AIRF && AIRF.band === BAND && !(d.lo <= AIRF.f + .5 && d.hi >= AIRF.f - .5);
    g.globalAlpha = dim ? .25 : 1; g.strokeStyle = d.color; g.lineWidth = on ? 3 : 1.5; g.setLineDash(d.confidence === "possible" ? [4, 3] : []);
    if (on) { g.fillStyle = d.color + "33"; g.fillRect(xa, ya, xb - xa, yb - ya); }
    g.strokeRect(xa + .5, ya + .5, Math.max(2, xb - xa - 1), Math.max(2, yb - ya - 1)); g.setLineDash([]);
    if (yb - ya >= 14 && xb - xa >= 24) {
      const s = saysName(d) || (d.kind === "wifi" && d.channel ? "Wi-Fi " + d.channel : KIND_TAG[d.kind] || ""); const ly = Math.max(ya, G.wy0);
      if (s && yb - ly > 14) { g.font = "600 10px system-ui"; g.textAlign = "left"; const w = g.measureText(s).width + 8;
        if (!tags.some(([x, y, tw]) => xa < x + tw && x < xa + w && Math.abs(y - ly) < 14)) { tags.push([xa, ly, w]); g.fillStyle = d.color; g.fillRect(xa + 1, ly + 1, w, 14); g.fillStyle = inkOn(d.color); g.fillText(s, xa + 5, ly + 11.5); }
      }
    }
    g.globalAlpha = 1; HITS.boxes.push({d: {...d, band: BAND}, xa, xb, ya: Math.max(ya, G.wy0), yb});
  }
}
function drawTags(g){                                        // narrow signals heard in the last minutes, tagged on the live spectrum
  const C = CLS[BAND]; if (!C || !isLive() || HOVSPEC || !YS) return;
  const ends = []; g.save(); g.font = "600 10px system-ui"; g.textAlign = "center";
  for (const d of [...C.detections].sort((a, b) => a.center - b.center)) {
    if (d.hi - d.lo > 3 || d.kind === "spur") continue;
    const x = X(d.center); if (x < G.x0 || x > G.x1) continue;
    const s = saysName(d) || (d.media ? {audio: "♪", pictures: "IMG", video: "TV"}[d.media.type] : KIND_TAG[d.kind] || "•"), w = Math.max(16, g.measureText(s).width + 9);
    let r = ends.findIndex(e => x - w / 2 > e + 2); if (r < 0) { if (ends.length >= 2) continue; r = ends.length; ends.push(0); } ends[r] = x + w / 2;
    const y = G.sy1 - 18 - r * 17 - (BAND === "dect" || BAND === "wifi5" ? 20 : 0); if (y < G.sy0 + 20) continue;
    pill(g, x - w / 2, y, w, 14, d.color); g.fillStyle = inkOn(d.color); g.fillText(s, x, y + 10.5);
    HITS.tags.push({d: {...d, band: d.band || BAND}, xa: x - w / 2, xb: x + w / 2, ya: y, yb: y + 14});
  }
  if (BAND === "wifi") { const n = PILINK.now; if (n && n.state === "connected" && n.freq < 2500) { const s = `Pi · ch ${n.channel}`, w = g.measureText(s).width + 10, x = X(n.freq); if (x > G.x0 && x < G.x1) { pill(g, x - w / 2, G.sy0 + 26, w, 14, css("--ink")); g.fillStyle = css("--panel"); g.fillText(s, x, G.sy0 + 36.5); } } }
  g.restore();
}
const piDesc = e => !e ? "unknown" : e.state === "connected" ? `ch ${e.channel}${e.ap ? " · " + e.ap : ""}` : e.state === "off" ? "radio off" : e.state;
function drawPiEvents(g, ta, tb){                            // the Pi's own Wi-Fi changing channel: it transmits right beside the receiver
  const L = [...PILINK.events].reverse().filter(e => e.ts >= ta && e.ts <= tb); let last = -99; g.font = "600 11px system-ui";
  g.strokeStyle = "rgba(255,255,255,.8)"; g.lineWidth = 1.2; g.setLineDash([2, 3]); g.beginPath();
  for (const e of L) { const y = Yt(e.ts); if (Math.abs(y - last) < 5) continue; last = y; g.moveTo(G.x0, y); g.lineTo(G.x1, y); }
  g.stroke(); g.setLineDash([]); last = -99; g.textAlign = "left";
  for (const e of L) {                                       // names after all the lines, and only where there's room to read them
    const y = Yt(e.ts), s = "Pi → " + piDesc(e), w = g.measureText(s).width + 12; if (Math.abs(y - last) < 40) continue; last = y;
    pill(g, G.x1 - w - 4, y - 8, w, 16, "#e7eaee"); g.fillStyle = "#111"; g.fillText(s, G.x1 - w + 2, y + 4);
  }
}
function drawStrikes(g, ta, tb){                             // lightning is heard on every low band at once: a mark at both edges, not across the signals
  if (!STRIKES.length || !bandOf(BAND) || bandOf(BAND).f_lo > 300) return; let last = -9; g.fillStyle = "#facc15"; g.strokeStyle = "rgba(0,0,0,.55)"; g.lineWidth = 1;
  for (const t of STRIKES) { if (t < ta || t > tb) continue; const y = Yt(t); if (Math.abs(y - last) < 4) continue; last = y;
    for (const x of [G.x0, G.x1 - 9]) { g.beginPath(); g.moveTo(x + 6, y - 7); g.lineTo(x + 1, y + 1); g.lineTo(x + 4, y + 1); g.lineTo(x + 3, y + 7); g.lineTo(x + 8, y - 1); g.lineTo(x + 5, y - 1); g.closePath(); g.stroke(); g.fill(); } }
}
const EV_C = "#7c3aed";
function drawEvents(g, ta, tb){
  let last = -99; const L = [...EVENTS].reverse().filter(ev => ev.ts >= ta && ev.ts <= tb); g.font = "600 11px system-ui"; g.strokeStyle = EV_C;
  for (const ev of L) { const y = Yt(ev.ts); g.lineWidth = EVEDIT && EVEDIT.id === ev.id ? 3 : 1.75; g.beginPath(); g.moveTo(G.x0, y); g.lineTo(G.x1, y); g.stroke(); }
  for (const ev of L) {                                      // names after all the lines, so none is struck through
    const y = Yt(ev.ts), hit = {ev, y}; let s = "⚑ " + ev.text; const most = (G.x1 - G.x0) * .5; if (g.measureText(s).width > most) { while (g.measureText(s + "…").width > most && s.length > 6) s = s.slice(0, -2); s += "…"; }
    if (y - last >= 17) { const w = g.measureText(s).width + 12, by = Math.max(G.wy0 + 1, y - 8); last = y; pill(g, G.x0 + 4, by, w, 16, EV_C); g.fillStyle = "#fff"; g.textAlign = "left"; g.fillText(s, G.x0 + 10, by + 12); Object.assign(hit, {xa: G.x0 + 4, xb: G.x0 + 4 + w, ya: by, yb: by + 16}); }
    HITS.events.push(hit);
  }
}
function hitAt(x, y){
  const inside = (h, p) => h.xa != null && x >= h.xa - p && x <= h.xb + p && y >= h.ya - p && y <= h.yb + p;
  const e = HITS.events.find(h => inside(h, 1)) || (y >= G.wy0 && x >= G.x0 && HITS.events.find(h => Math.abs(h.y - y) <= 3)); if (e) return {ev: e.ev};
  const t = HITS.tags.find(h => inside(h, 3)); if (t) return {d: t.d, h: t};
  const b = HITS.boxes.filter(h => inside(h, 2)).sort((p, q) => (p.xb - p.xa) - (q.xb - q.xa))[0]; return b ? {d: b.d, h: b} : null;
}

// ---------- the readout: one line that stays put instead of a tooltip chasing the mouse ----------
function readout(){
  const el = $("#readout"); let s; el.classList.toggle("idle", !HOV && !HOVSPEC);
  if (HOV && HOV.x >= G.x0 && HOV.x <= G.x1 && bandOf(BAND)) {
    const f = Fq(HOV.x), fs = `<b>${f.toFixed(fDp())} MHz</b>`, u = unit(BAND), L = v => v === v && v != null ? `${lv(BAND, v).toFixed(0)} ${u}` : "no data";
    if (HOV.y >= G.wy0) { const r = rowAt(Ty(HOV.y)), i = r ? Math.round((f - T.f_lo) / T.step) : 0; s = `${fmtD(Ty(HOV.y))}${SPAN <= 3600 ? ":" + String(new Date(Ty(HOV.y) * 1000).getSeconds()).padStart(2, "0") : ""} · ${fs} · ${r ? L(r.v[i] === 255 ? NaN : r.v[i] / 2) : "no sweep"}`; }
    else { const S = specNow(), i = S ? Math.round((f - S.f_lo) / S.step) : 0; s = S && S.max ? `${fs} · peak ${L(S.max[i])}${S.mean ? ` · average ${L(S.mean[i])}` : ""}` : fs; }
    if (HOV.hit) s = `<em>${HOV.hit.ev ? "⚑ " + esc(HOV.hit.ev.text) : esc(HOV.hit.d.label)}</em> · ${s}`;
  } else if (HOVSPEC) s = `Spectrum at ${fmtD(HOVSPEC.t)}`;
  else if (isLive()) { const B = bandOf(BAND), t = B && B.last_ts; s = `<i class="lg peak"></i>peak <i class="lg mean"></i>average${t ? ` · last sweep ${agoT(t)}` : ""}`; }
  else s = `<i class="lg peak"></i>peak <i class="lg mean"></i>average of ${winLabel()}`;
  put(el, s);
}
let hovTimer = 0, hovBin = null;
function hover(x, y){
  HOV = {x, y, hit: hitAt(x, y)};
  const c = HOV.hit ? "pointer" : x < G.x0 && y >= G.wy0 ? "ns-resize" : y > G.sy1 && y < G.wy0 && zoomed() ? "grab" : "crosshair"; if (cOver.style.cursor !== c) cOver.style.cursor = c;
  if (y >= G.wy0 && x >= G.x0) replay(Ty(y)); else unreplay();
  readout(); drawOver();
}
// The sweep under the mouse replaces the live spectrum: at once from the waterfall, then with its average line too
function replay(t){
  const r = rowAt(t); if (!r) return unreplay();
  if (hovBin === r.bin + "|" + T.key) return; hovBin = r.bin + "|" + T.key;
  HOVSPEC = {t: r.t, f_lo: T.f_lo, step: T.step, max: Float32Array.from(r.v, q => q === 255 ? NaN : q / 2)}; later(1);
  clearTimeout(hovTimer); const key = hovBin, b = BAND;
  hovTimer = setTimeout(async () => { try { const S = await j(`/api/spectrum_at?band=${b}&t0=${r.t.toFixed(1)}&t1=${(r.t + T.bw).toFixed(1)}`); if (hovBin === key && S.mean_avg && b === BAND) { HOVSPEC = {...parseSpec(S, bandOf(b)), t: r.t}; later(1); readout(); } } catch(e) {} }, 180);
}
function unreplay(){ if (!HOVSPEC) return; clearTimeout(hovTimer); hovBin = null; HOVSPEC = null; draw(); }
function hoverEnd(){ HOV = null; unreplay(); readout(); drawOver(); }

// ---------- moving through time and frequency ----------
let settleT = 0, anim = 0;
const VIEW_SUBS = [];                                        // run when the window has stopped moving
function settle(ms = 220){ clearTimeout(settleT); settleT = setTimeout(() => { ensure(); if (!isLive()) { viewSpec(); draw(); } VIEW_SUBS.forEach(f => f()); }, ms); }
function setEnd(t1, quick){
  const now = nowS(); TEND = t1 == null || t1 >= now - SPAN * .004 ? null : Math.max(t1, now - KEEP_S + SPAN);
  if (!isLive() && HOVSPEC && !quick) unreplay();
  hidePop(); updateShuttle(); readout(); draw(); settle();
}
function glide(t1){                                          // a short slide, so a jump reads as movement
  cancelAnimationFrame(anim); const from = win()[1], to = Math.min(t1, nowS()), s = performance.now();
  if (matchMedia("(prefers-reduced-motion: reduce)").matches || Math.abs(to - from) > SPAN * 3) return setEnd(to);
  const go = n => { const k = Math.min(1, (n - s) / 220), e = 1 - (1 - k) ** 3; setEnd(from + (to - from) * e, true); if (k < 1) anim = requestAnimationFrame(go); }; anim = requestAnimationFrame(go);
}
const shuttleBy = fr => glide(win()[1] + fr * SPAN);
function setSpan(s, end){ SPAN = clamp(s, 60, 604800); if (RANGE_NAME[SPAN]) store.set("span", SPAN); TEND = end == null || end >= nowS() - SPAN * .004 ? null : end; unreplay(); updateShuttle(); draw(); settle(60); }
function setZoom(a, b){
  const full = fullWin(BAND), B = bandOf(BAND), w = clamp(b - a, B.step * 12, full[1] - full[0]);
  if (w >= (full[1] - full[0]) * .995) delete ZOOM[BAND];
  else { a = clamp((a + b) / 2 - w / 2, full[0], full[1] - w); ZOOM[BAND] = [a, a + w]; }
  store.set("zoom", JSON.stringify(ZOOM)); zoomChip(); hidePop(); draw(); settle();
}
function zoomChip(){ const c = $("#zoomchip"); c.hidden = !zoomed(); if (!c.hidden) { const [a, b] = fWin(); put(c, `${a.toFixed(fDp())}–${b.toFixed(fDp())} MHz ${icon("x")}`); } }
$("#zoomchip").onclick = () => { delete ZOOM[BAND]; store.set("zoom", JSON.stringify(ZOOM)); zoomChip(); draw(); settle(); };
$("#zoomchip").title = "Back to the whole band";
const sliderSpan = () => Math.min(KEEP_S, Math.max(86400, SPAN * 48));
let scrubbing = false;
function updateShuttle(){
  $$("#range button").forEach(b => b.setAttribute("aria-pressed", +b.dataset.s === Math.round(SPAN)));
  $("#live").setAttribute("aria-pressed", isLive()); put($("#shlab"), esc(winLabel()));
  if (!scrubbing) $("#scrub").value = 1000 * (1 - (nowS() - win()[1]) / sliderSpan());
}
$("#scrub").addEventListener("input", e => { scrubbing = true; cancelAnimationFrame(anim); const v = +e.target.value; setEnd(v >= 998 ? null : nowS() - (1 - v / 1000) * sliderSpan()); });
$("#scrub").addEventListener("change", () => { scrubbing = false; });
$("#live").onclick = () => glide(nowS());
$("#shuttle").addEventListener("click", e => { const b = e.target.closest("[data-sh]"); if (b) shuttleBy(+b.dataset.sh); });
$("#range").addEventListener("click", e => { const b = e.target.closest("button"); if (b) setSpan(+b.dataset.s, TEND); });
$("#kind").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; KIND = b.dataset.k; store.set("kind", KIND); syncKind(); ensure(); });
const syncKind = () => $$("#kind button").forEach(b => b.setAttribute("aria-pressed", b.dataset.k === KIND)); syncKind();
$("#showboxes").onclick = () => { SHOWBOX = !SHOWBOX; store.set("boxes", SHOWBOX ? "1" : "0"); $("#showboxes").setAttribute("aria-pressed", SHOWBOX); drawOver(); };
$("#showboxes").setAttribute("aria-pressed", SHOWBOX);

// ---------- mouse, touch and wheel ----------
const PTR = new Map(); let DRAG = null;
const at = e => { const r = cOver.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
cOver.addEventListener("pointerdown", e => {
  if (e.button) return; const [x, y] = at(e); PTR.set(e.pointerId, [x, y]); try { cOver.setPointerCapture(e.pointerId); } catch(err) {}
  cancelAnimationFrame(anim);
  if (PTR.size === 2) { const [p, q] = [...PTR.values()]; SEL = TSEL = null; DRAG = {mode: "pinch", dx: Math.max(40, Math.abs(p[0] - q[0])), dy: Math.max(40, Math.abs(p[1] - q[1])), horiz: Math.abs(p[0] - q[0]) > Math.abs(p[1] - q[1]), f: Fq((p[0] + q[0]) / 2), t: Ty((p[1] + q[1]) / 2), fw: fWin(), win: win()}; return; }
  DRAG = {x, y, mode: x < G.x0 && y >= G.wy0 ? "time" : y > G.sy1 && y < G.wy0 && zoomed() ? "fpan" : null, touch: e.pointerType === "touch", end: win()[1], fw: fWin(), v: 0, ly: y, lt: e.timeStamp};
  if (DRAG.mode === "time") TSEL = [Ty(y), Ty(y)];
});
cOver.addEventListener("pointermove", e => {
  const [x, y] = at(e); if (PTR.has(e.pointerId)) PTR.set(e.pointerId, [x, y]);
  if (!DRAG) { if (e.pointerType !== "touch") hover(x, y); return; }
  const D = DRAG;
  if (D.mode === "pinch") {
    if (PTR.size < 2) return; const [p, q] = [...PTR.values()];
    if (D.horiz) { const k = D.dx / Math.max(20, Math.abs(p[0] - q[0])), w = (D.fw[1] - D.fw[0]) * k, r = (D.f - D.fw[0]) / (D.fw[1] - D.fw[0]); setZoom(D.f - r * w, D.f + (1 - r) * w); }
    else { const k = D.dy / Math.max(20, Math.abs(p[1] - q[1])), s = (D.win[1] - D.win[0]) * k, r = (D.win[1] - D.t) / (D.win[1] - D.win[0]); setSpan(s, D.t + r * clamp(s, 60, 604800)); }
    return;
  }
  const dx = x - D.x, dy = y - D.y;
  if (!D.mode) {
    if (Math.hypot(dx, dy) < 6) return;
    D.mode = Math.abs(dy) > Math.abs(dx) && D.y >= G.wy0 ? "pan" : "freq"; hideSel(); hidePop(); HOV = null; unreplay(); readout();
    cOver.classList.toggle("grabbing", D.mode === "pan"); if (D.mode === "freq") SEL = {a: Fq(D.x), b: Fq(x)};
  }
  if (D.mode === "pan") { const dt = e.timeStamp - D.lt; if (dt > 0) { D.v = .7 * D.v + .3 * (y - D.ly) / dt; D.ly = y; D.lt = e.timeStamp; } setEnd(D.end + dy / (G.wy1 - G.wy0) * SPAN, true); }
  else if (D.mode === "freq") { SEL.b = Fq(x); drawOver(); }
  else if (D.mode === "time") { TSEL[1] = Ty(y); drawOver(); }
  else if (D.mode === "fpan") { const w = D.fw[1] - D.fw[0], d = -dx / (G.x1 - G.x0) * w; setZoom(D.fw[0] + d, D.fw[1] + d); }
});
function drop(e){
  if (!PTR.delete(e.pointerId)) return; const D = DRAG; if (!D) return;
  if (D.mode === "pinch") { if (!PTR.size) DRAG = null; return; }
  DRAG = null; cOver.classList.remove("grabbing"); const [x, y] = at(e);
  if (e.type === "pointercancel") { SEL = TSEL = null; drawOver(); return; }
  if (D.mode === "pan") { if (D.touch && Math.abs(D.v) > .15 && e.timeStamp - D.lt < 80) coast(D.v); }
  else if (D.mode === "freq") { if (Math.abs(X(SEL.a) - X(SEL.b)) < 6) { SEL = null; drawOver(); } else showSel(); }
  else if (D.mode === "time") { const s = TSEL; TSEL = null; if (Math.abs(y - D.y) >= 6) setSpan(Math.max(60, Math.abs(s[1] - s[0])), Math.max(...s)); else { drawOver(); openEvent({ts: s[0]}, e.clientX, e.clientY); } }
  else if (!D.mode) click(x, y, e);
}
cOver.addEventListener("pointerup", drop); cOver.addEventListener("pointercancel", drop);
cOver.addEventListener("pointerleave", e => { if (!DRAG && e.pointerType !== "touch") hoverEnd(); });
function coast(v){ let l = performance.now(); const go = n => { const dt = n - l; l = n; v *= Math.exp(-dt / 320); setEnd(win()[1] + v * dt / (G.wy1 - G.wy0) * SPAN, true); if (Math.abs(v) > .02 && !(isLive() && v > 0)) anim = requestAnimationFrame(go); }; anim = requestAnimationFrame(go); }
function click(x, y, e){
  hideSel(); if (e.pointerType === "touch") hover(x, y);
  const h = hitAt(x, y);
  if (h && h.ev) return openEvent(h.ev, e.clientX, e.clientY);
  if (h) { if (PIN && PIN.key === boxKey(h.d)) return unpin(); return pin(h.d, x, y); }
  if (x < G.x0) return;
  const f = Fq(x), again = AIRF && Math.abs(X(AIRF.f) - x) < 5; unpin(); AIRF = again ? null : {band: BAND, f}; showTab("signals", true); renderAir(); drawOver();
}
cOver.addEventListener("dblclick", () => { if (zoomed()) $("#zoomchip").click(); });
cOver.addEventListener("contextmenu", e => { const [, y] = at(e); if (y < G.wy0) return; e.preventDefault(); openEvent({ts: Ty(y)}, e.clientX, e.clientY); });
cOver.addEventListener("wheel", e => {
  e.preventDefault(); if (!bandOf(BAND)) return; const [x, y] = at(e), k = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? 400 : 1, dx = e.deltaX * k, dy = e.deltaY * k; cancelAnimationFrame(anim);
  if (e.ctrlKey || e.metaKey) { const [a, b] = fWin(), f = Fq(x), s = Math.exp(clamp(dy, -60, 60) * .008), r = (f - a) / (b - a), w = (b - a) * s; return setZoom(f - r * w, f + (1 - r) * w); }
  if (x < G.x0 && y >= G.wy0) { const [a, b] = win(), t = Ty(y), s = clamp(SPAN * Math.exp(clamp(dy, -60, 60) * .006), 60, 604800), r = (b - t) / (b - a); return setSpan(s, t + r * s); }
  if (Math.abs(dx) > Math.abs(dy) || e.shiftKey) { if (zoomed()) { const [a, b] = fWin(), d = (e.shiftKey && !dx ? dy : dx) / (G.x1 - G.x0) * (b - a); setZoom(a + d, b + d); } return; }
  setEnd(win()[1] - dy / (G.wy1 - G.wy0) * SPAN, true); if (HOV) hover(x, y);
}, {passive: false});
$("#split").addEventListener("pointerdown", e => {
  const s = $("#split"); e.preventDefault(); s.setPointerCapture(e.pointerId);
  const mv = m => { const r = $("#plot").getBoundingClientRect(); SPLIT = clamp((m.clientY - r.top - AXIS / 2) / (r.height - AXIS), .12, .7); layout(); };
  s.addEventListener("pointermove", mv); s.addEventListener("pointerup", () => { s.removeEventListener("pointermove", mv); store.set("split", SPLIT.toFixed(3)); ensure(); }, {once: true});
});
new ResizeObserver(() => { layout(); settle(300); }).observe($("#plot"));

// ---------- a selected range ----------
function showSel(){
  const bar = $("#selbar"), a = Math.min(SEL.a, SEL.b), b = Math.max(SEL.a, SEL.b), scan = bar.querySelector('[data-a="scan"]'); bar.hidden = false;
  scan.disabled = b - a > 300 || b - a < .5; scan.title = scan.disabled ? "A focus scan covers 0.5 to 300 MHz" : "Sweep only this range, more finely; every other band pauses";
  const r = rxList().filter(x => x.streams && x.ranges.some(q => q[0] <= a && b <= q[1])); bar.querySelector('[data-a="listen"]').hidden = !r.length;
  bar.querySelector('[data-a="rec"]').hidden = b - a > 9 || !rxList().some(x => x.gapfree && x.ranges.some(q => q[0] <= a && b <= q[1]));
  bar.querySelector('[data-a="still"]').hidden = b - a > 40 || !canStill((a + b) / 2);
  bar.style.left = clamp((X(a) + X(b)) / 2 - bar.offsetWidth / 2, 4, G.w - bar.offsetWidth - 4) + "px"; bar.style.top = G.wy0 + 10 + "px";
}
function hideSel(){ if (!SEL && $("#selbar").hidden) return; SEL = null; $("#selbar").hidden = true; drawOver(); }
$("#selbar").addEventListener("click", async e => {
  const btn = e.target.closest("button"); if (!btn || !SEL) return; const a = Math.min(SEL.a, SEL.b), b = Math.max(SEL.a, SEL.b), act = btn.dataset.a;
  if (act === "cancel") return hideSel();
  if (act === "zoom") { hideSel(); return setZoom(a, b); }
  if (act === "listen") { hideSel(); return openListen(+((a + b) / 2).toFixed(4)); }
  if (act === "scan" && !armed(btn, `Pause everything else and scan ${a.toFixed(1)}–${b.toFixed(1)}?`)) return;
  const was = btn.textContent; btn.disabled = true; btn.textContent = "Starting…";
  try {
    if (act === "still") { hideSel(); await takeStill((a + b) / 2); }
    else if (act === "iq" || act === "rec") { const r = await postJSON(`/api/iq?lo=${a.toFixed(4)}&hi=${b.toFixed(4)}${act === "rec" ? "&gapfree=1" : ""}&by=page`, {}); IQOPEN.add(r.id); hideSel(); showTab("signals", true); refreshIQ(); }
    else { await postJSON(`/api/scan?mode=focus&lo=${a.toFixed(3)}&hi=${b.toFixed(3)}`, {}); hideSel(); await refreshLive(); }
    btn.textContent = was;
  } catch(err) { btn.textContent = "Failed: " + err.message; setTimeout(() => btn.textContent = was, 4000); }
  btn.disabled = false;
});

// ---------- one signal, picked on the chart or in the list ----------
function pin(d, x, y){
  AIRF = null; PIN = {key: boxKey(d), band: d.band}; HILITE = {band: d.band, lo: d.lo, hi: d.hi, color: d.color}; renderAir(); drawOver();
  const pop = $("#detpop"); pop.innerHTML = `<button class="ibtn x" data-unpin aria-label="Close">${icon("x")}</button>` + detDetailsHTML(d) + `<div class="popact"><button class="btn sm" data-zoomto="${d.lo}|${d.hi}">Zoom to it</button>${stillBtn(d)}</div>`; pop.style.setProperty("--cc", d.color); pop.hidden = false;
  if (x == null) { x = X((d.lo + d.hi) / 2); y = G.wy0 + 20; }
  pop.style.left = clamp(x + 16, 4, Math.max(4, G.w - pop.offsetWidth - 6)) + "px"; pop.style.top = clamp(y - 10, 4, Math.max(4, G.h - pop.offsetHeight - 6)) + "px";
}
function hidePop(){ $("#detpop").hidden = true; }
function unpin(){ if (!PIN && $("#detpop").hidden) return; PIN = null; HILITE = null; hidePop(); renderAir(); drawOver(); }
$("#detpop").addEventListener("click", e => { if (e.target.closest("[data-unpin]")) unpin(); const z = e.target.closest("[data-zoomto]"); if (z) { const [a, b] = z.dataset.zoomto.split("|").map(Number), w = Math.max((b - a) * 3, bandOf(BAND).step * 60); setZoom((a + b) / 2 - w / 2, (a + b) / 2 + w / 2); } });

// ---------- when there is nothing to draw, say why ----------
function showEmpty(){
  const el = $("#empty"), B = bandOf(BAND), has = T && T.band === BAND && T.has && T.has.some(x => x); if (!B || !META) return;
  if (has || LATEST[BAND] && LATEST[BAND].max && isLive()) { el.hidden = true; return; }
  const a = assignOf(BAND), rx = (META.receivers || {})[a]; let h;
  if (BAND === "focus") h = "<b>Starting the focus scan…</b>";
  else if (a) h = isLive() ? `<b>Waiting for the first sweep</b><p>${esc(B.short)} is swept by the ${esc(rx ? rx.name : a)}${B.every_s ? `, every ${fmtS(B.every_s)}` : ""}.</p>` : `<b>No sweeps recorded here</b><p>Nothing was recorded on ${esc(B.short)} in ${esc(winLabel())}.</p>`;
  else {
    const can = canTune(B.f_lo, B.f_hi);
    h = `<b>${esc(B.short)} isn't being scanned</b><p>${can.length ? "Give it a receiver to start collecting. Each band added makes that receiver's cycle a little longer." : "No receiver here reaches these frequencies."}</p>${can.map(d => `<button class="btn go" data-scanwith="${d}">Scan with ${esc(rxName(d))}</button>`).join(" ")}`;
  }
  put(el, h); el.hidden = false;
}
const canTune = (lo, hi) => Object.entries(META.receivers || {}).filter(([, r]) => (r.rx || []).some(([a, b]) => Math.min(hi, b) - Math.max(lo, a) >= (hi - lo) * .3)).map(([d]) => d);
$("#empty").addEventListener("click", async e => { const b = e.target.closest("[data-scanwith]"); if (!b) return; b.disabled = true; try { await postJSON("/api/hw/config", {device: b.dataset.scanwith, key: "bands", value: {band: BAND, on: true}}); await refreshLive(); } catch(err) { b.textContent = err.message; } });
