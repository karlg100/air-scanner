// The band dialog: a map of the spectrum with every band on it, what each receiver reaches and how well its antenna
// hears there, and the same bands as a list, lowest frequency first.
let BCAT = null, OV = null;                                  // /api/bands and /api/overview
const rxList = () => BCAT ? BCAT.receivers : [];
const canListen = f => rxList().some(r => r.plays.some(q => q[0] <= f && f <= q[1]));   // a receiver here can play sound at this frequency
const antProfile = v => BCAT && BCAT.antennas.find(a => a.value === v);
const FIT_C = {good: "#22a55b", usable: "#e0a100", poor: "#dc4a4a"}, FIT_T = {good: "suits it", usable: "usable", poor: "poor"};
const ZONES = [["HF", .1, 30, "Shortwave"], ["VHF", 30, 300, "FM, aircraft, marine"], ["UHF", 300, 3000, "Sensors, TV, phones, Wi-Fi"], ["SHF", 3000, 6500, "5 GHz Wi-Fi"]];
const RXSTATE = {ok: ["", "scanning"], listening: ["", "listening, sweeps paused"], disabled: ["off", "turned off"], absent: ["off", "not plugged in"], gone: ["off", "not plugged in"], stalled: ["bad", "stalled"], stopped: ["bad", "stopped"], error: ["bad", "error"]};
const rxState = r => RXSTATE[r.state] || (r.state ? ["", r.state] : ["off", "not connected"]);
let BQ = {q: "", show: "on", region: store.get("region", "all")};
let MR = null, MHOT = null, mapAnim = 0;                     // frequencies on the map, the band pointed at
async function loadCat(){ BCAT = await j("/api/bands"); antButton(); return BCAT; }
const bmsg = (t, bad) => { const m = $("#bdlg-msg"); m.textContent = t || ""; m.classList.toggle("bad", !!bad); };
async function openBands(){
  const d = $("#banddlg"); if (!d.open) d.showModal(); (matchMedia("(hover:hover)").matches ? $("#bq") : d).focus(); bmsg("");
  if (BCAT) renderBands(true);
  try { await loadCat(); if (d.open) renderBands(true); } catch(e) { bmsg("Couldn't load the bands: " + e.message, true); }
  try { OV = await j("/api/overview?seconds=3600"); if (d.open) renderBandList(); } catch(e) {}
}
$("#bandbtn").onclick = openBands;
$("#banddlg").addEventListener("close", () => { MR = null; MHOT = null; });

// ---------- which bands ----------
const reach = b => Object.entries(b.support).filter(([, v]) => v !== "no").map(([d]) => d);
const regionOk = b => BQ.region === "all" || !b.region || b.region === BQ.region || b.assigned;
const bandRx = b => b.assigned || reach(b).sort((p, q) => FITS[(b.antenna[q] || {}).fit] - FITS[(b.antenna[p] || {}).fit] || 0)[0];
const FITS = {good: 3, usable: 2, undefined: 1, poor: 0};
const bandFit = b => { const r = bandRx(b); return r && b.antenna[r] || null; };
const isSurvey = b => /survey$/.test(b.id);
const small = () => matchMedia("(max-width:860px)").matches;                 // little room: the map then shows only what the filter asks for
const onMap = () => BCAT.bands.filter(b => !isSurvey(b) && (b.assigned || regionOk(b) && (reach(b).length || BQ.show === "all") && !(BQ.show === "on" && small()))).sort((a, b) => a.lo - b.lo || b.hi - a.hi);
function mapLimits(){
  const bs = onMap(), rs = rxList().flatMap(r => r.ranges); let lo = Math.min(...bs.map(b => b.lo), ...rs.map(r => r[0])), hi = Math.max(...bs.map(b => b.hi), ...rs.map(r => r[1]));
  if (!isFinite(lo)) { lo = 24; hi = 6000; } return [Math.max(.05, lo / 1.12), hi * 1.08];
}

// ---------- the map ----------
const MAP = {left: 0, w: 900};
const mx = f => MAP.left + Math.log(f / MR[0]) / Math.log(MR[1] / MR[0]) * (MAP.w - MAP.left - 8);
const mf = x => MR[0] * Math.exp((x - MAP.left) / (MAP.w - MAP.left - 8) * Math.log(MR[1] / MR[0]));
const mfmt = f => f < 1 ? Math.round(f * 1000) + "k" : f >= 1000 ? +(f / 1000).toFixed(2) + "G" : +f.toFixed(f < 10 ? 1 : 0) + "";
function logTicks(lo, hi, px){                               // round frequencies, denser as you zoom in
  const out = [], per = px / Math.log10(hi / lo);
  for (let p = Math.floor(Math.log10(lo)); p <= Math.ceil(Math.log10(hi)); p++) for (const k of per > 900 ? [1,1.2,1.4,1.6,1.8,2,2.5,3,3.5,4,4.5,5,6,7,8,9] : per > 380 ? [1,1.5,2,3,4,5,6,8] : per > 170 ? [1,2,5] : [1,3]) { const f = k * 10 ** p; if (f >= lo && f <= hi) out.push(f); }
  if (out.length < 4) { const s = 10 ** Math.floor(Math.log10((hi - lo) / 5)), st = [1, 2, 5].map(k => k * s).find(q => (hi - lo) / q <= 9) || s * 10; out.length = 0; for (let f = Math.ceil(lo / st) * st; f <= hi; f += st) out.push(+f.toFixed(6)); }
  return out;
}
const textW = (() => { const g = document.createElement("canvas").getContext("2d"); return (s, font = "600 11px system-ui") => { g.font = font; return g.measureText(s).width; }; })();
// Response of an antenna across the map as an SVG area, cut into stretches of one colour: good, usable, poor
function curve(p, cm, ranges, y0, h, xOf, fOf, xa, xb){
  let out = "", run = null, prev = null; const Y = v => y0 + h - Math.max(.04, 1 + v / 24) * h;
  const flush = () => { if (run && run.pts.length > 1) { const s = run.pts.map(q => q.join(",")).join(" "); out += `<polygon points="${run.pts[0][0]},${y0 + h} ${s} ${run.pts.at(-1)[0]},${y0 + h}" fill="${run.c}" fill-opacity=".28"/><polyline points="${s}" fill="none" stroke="${run.c}" stroke-width="1.6"/>`; } run = null; };
  for (let x = xa; x <= xb; x += 2) {
    const f = fOf(x); if (ranges && !ranges.some(([a, b]) => a <= f && f <= b)) { flush(); prev = null; continue; }
    const v = AntModel.db(p, f, cm), c = v == null ? "#8a94a3" : FIT_C[AntModel.grade(v)], pt = [x, +(v == null ? y0 + h * .5 : Y(v)).toFixed(1)];
    if (!run || run.c !== c) { flush(); run = {c, pts: prev ? [prev, pt] : [pt]}; } else run.pts.push(pt); prev = pt;
  }
  flush(); return out;
}
function renderMap(){
  const box = $("#bmap"); if (!BCAT || !box.clientWidth) return; const phone = box.clientWidth < 640;
  MAP.w = box.clientWidth; MAP.left = phone ? 0 : 196; if (!MR) MR = mapLimits();
  if (!box.firstChild) box.innerHTML = `<svg id="bsvg" role="img" aria-label="Map of the bands by frequency"></svg><div id="brx"></div><button class="btn sm mapall" id="mapall">Show everything</button>`;
  const bs = onMap(), full = mapLimits(), W = MAP.w, L = MAP.left, zoomedMap = MR[0] > full[0] * 1.02 || MR[1] < full[1] / 1.02; $("#mapall").hidden = !zoomedMap;
  let s = "", grid = "";
  for (const [n, a, b, t] of ZONES) { const xa = Math.max(L, mx(a)), xb = Math.min(W - 8, mx(b)); if (xb - xa < 4) continue; const wd = xb - xa - 2;
    s += `<g class="zone" data-z="${a}|${b}"><title>Zoom to ${n}</title><rect x="${xa + 1}" y="0" width="${wd}" height="22" rx="6"/><text x="${(xa + xb) / 2}" y="15" text-anchor="middle">${wd > textW(n + "  " + t) + 20 ? `<tspan class="zn">${n}</tspan> <tspan class="zt">${t}</tspan>` : wd > 26 ? `<tspan class="zn">${n}</tspan>` : ""}</text></g>`; }
  // lanes: scanned bands first, so they get their names; the rest fill in around them
  const lanes = [], placed = []; const place = (xa, xb) => { let i = lanes.findIndex(l => l.every(([a, b]) => xb < a - 3 || xa > b + 3)); if (i < 0) { i = lanes.length; lanes.push([]); } lanes[i].push([xa, xb]); return i; };
  for (const b of [...bs.filter(b => b.assigned), ...bs.filter(b => !b.assigned)]) {
    const a0 = mx(b.lo), b0 = mx(b.hi); if (b0 < L || a0 > W - 8) continue;
    const w = Math.max(6, b0 - a0), x = Math.max(L, (a0 + b0) / 2 - w / 2), wv = Math.min(w, W - 8 - x), tw = textW(b.short), inside = wv >= tw + 10, room = b.assigned || lanes.length < 4;
    const side = !inside && (x + wv + tw + 7 < W - 8 ? "r" : "l"); let ext = inside ? [x, x + wv] : side === "r" ? [x, x + wv + tw + 7] : [x - tw - 7, x + wv], lab = true;
    if (!b.assigned && !inside) { const fits = lanes.slice(0, 5).some(l => l.every(([p, q]) => ext[1] < p - 3 || ext[0] > q + 3)); if (!fits && lanes.length >= 4) { lab = false; ext = [x, x + wv]; } }
    placed.push({b, x, w: wv, lane: place(...ext), inside, side, lab});
  }
  const top = 32, lh = 25, nL = Math.max(2, lanes.length), yA = top + nL * lh + 4;
  for (const {b, x, w, lane, inside, side, lab} of placed) {
    const y = top + lane * lh, c = bandColor(b.id), can = reach(b).length, f = bandFit(b), cls = `mb${b.assigned ? " on" : can ? "" : " no"}${b.id === BAND ? " cur" : ""}${MHOT === b.id ? " hot" : ""}`;
    s += `<g class="${cls}" data-b="${b.id}" style="--cc:${c}"><rect class="hit" x="${x - 3}" y="${y - 2}" width="${w + 6}" height="${lh}"/><rect class="bar" x="${x.toFixed(1)}" y="${y}" width="${w.toFixed(1)}" height="17" rx="${Math.min(5, w / 2.5)}"/>${f ? `<rect x="${x.toFixed(1)}" y="${y + 18.5}" width="${w.toFixed(1)}" height="2.5" rx="1.2" fill="${FIT_C[f.fit]}"/>` : ""}` +
      (lab ? inside ? `<text class="in" x="${x + w / 2}" y="${y + 12.5}" text-anchor="middle" style="fill:${b.assigned ? inkOn(c) : "var(--muted)"}">${esc(b.short)}</text>` : `<text x="${side === "r" ? x + w + 5 : x - 5}" y="${y + 12.5}" text-anchor="${side === "r" ? "start" : "end"}">${esc(b.short)}</text>` : "") + `</g>`;
  }
  s += `<line class="ax" x1="${L}" x2="${W - 8}" y1="${yA}" y2="${yA}"/>`; let lastX = -99;
  const rows = rxList(), rh = phone ? 74 : 54, yR = yA + 24, H = yR + rows.length * rh + 2;
  for (const f of logTicks(MR[0], MR[1], W - L)) { const x = mx(f); grid += `<line class="gl" x1="${x}" x2="${x}" y1="${top - 6}" y2="${H}"/>`; const t = mfmt(f), tw = textW(t, "11px system-ui"); if (x - tw / 2 > lastX + 8 && x + tw / 2 < W - 4) { s += `<text class="tk" x="${x}" y="${yA + 14}" text-anchor="middle">${t}</text>`; lastX = x + tw / 2; } }
  if (!phone) s += `<text class="tk" x="0" y="${yA + 14}">MHz, G = GHz</text>`;
  rows.forEach((r, i) => {
    const y = yR + i * rh + (phone ? 24 : 6), h = 38, p = antProfile(r.antenna);
    s += `<g class="rxrow" data-rx="${r.id}"><rect class="rbg" x="${L}" y="${y}" width="${W - 8 - L}" height="${h}" rx="6"/>`;
    for (const [a, b] of r.ranges) { const xa = Math.max(L, mx(a)), xb = Math.min(W - 8, mx(b)); if (xb > xa) s += `<rect class="rin" x="${xa}" y="${y}" width="${xb - xa}" height="${h}" rx="5"/>`; }
    s += curve(p, r.antenna_cm, r.ranges, y + 3, h - 3, mx, mf, L, W - 8); if (!r.ranges.some(([a, b]) => b > MR[0] && a < MR[1])) s += `<text class="tk" x="${(L + W) / 2}" y="${y + h / 2 + 4}" text-anchor="middle">Doesn't reach this part of the spectrum</text>`;
    else if (!p || p.kind === "unknown") s += `<text class="tk" x="${(L + W) / 2}" y="${y + h / 2 - 5}" text-anchor="middle">Pick its antenna to see where it hears best</text>`;
    s += `</g>`;
  });
  s += `<line id="mguide" class="guide" y1="${top - 6}" y2="${H}" hidden/>`;
  const svg = $("#bsvg"); svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.setAttribute("height", H); svg.innerHTML = grid + s;
  put($("#brx"), rows.map((r, i) => { const st = rxState(r); return `<div class="rxl" style="top:${yR + i * rh + (phone ? 0 : 6)}px;width:${phone ? W - 8 : L - 12}px"><span><i class="stdot ${st[0] || "ok"}" title="${esc(st[1])}"></i><b>${esc(r.name)}</b></span><button class="antpick" data-ant="${r.id}" title="Choose the antenna on the ${esc(r.name)}">${icon("ant")}<em>${esc(r.antenna === "unknown" ? "Pick its antenna" : shortAnt(r.antenna_label))}${r.antenna_cm ? ` · ${+r.antenna_cm} cm` : ""}</em></button></div>`; }).join(""));
  if (!MHOT) bandInfo();
}
const shortAnt = l => l.replace(/ \(.*/, "").replace(/ \/ board antenna/, "").replace("Small whip that came with the dongle", "Whip from the dongle kit").replace(" for weather satellites", "");
function mapTo(a, b){                                        // glide the map to another stretch of spectrum
  const full = mapLimits(); a = Math.max(full[0], a); b = Math.min(full[1], b); if (b / a < 1.02) return; const f = MR.slice(), s = performance.now(); cancelAnimationFrame(mapAnim);
  const go = n => { const k = Math.min(1, (n - s) / 260), e = 1 - (1 - k) ** 3; MR = [f[0] * (a / f[0]) ** e, f[1] * (b / f[1]) ** e]; renderMap(); if (k < 1) mapAnim = requestAnimationFrame(go); }; mapAnim = requestAnimationFrame(go);
}
function bandInfo(b, f, rx){
  const el = $("#binfo"); let s;
  if (b) { const ft = bandFit(b), r = bandRx(b); s = `<b>${esc(b.label)}</b> ${fmtRange(b.lo, b.hi)} · ${b.assigned ? "scanned by the " + esc(rxName(b.assigned)) : reach(b).length ? "not scanned" : "no receiver here reaches it"}${ft ? ` · <span style="color:${FIT_C[ft.fit]}">●</span> antenna ${FIT_T[ft.fit]}` : ""}`; }
  else if (rx && f) { const p = antProfile(rx.antenna), v = rx.ranges.some(([a, z]) => a <= f && f <= z) ? AntModel.db(p, f, rx.antenna_cm) : undefined; s = `<b>${fmtMHz(+f.toPrecision(3))}</b> · ${v === undefined ? `the ${esc(rx.name)} doesn't reach this` : v == null ? "antenna not set" : v > -.5 ? `the ${esc(rx.name)}'s antenna is at its best here` : `the ${esc(rx.name)}'s antenna hears about ${Math.round(-v)} dB less than at its best`}`; }
  else s = `<span class="lgd"><i style="background:var(--accent)"></i>scanned</span><span class="lgd"><i class="o"></i>available</span><span class="lgd"><i style="background:${FIT_C.good}"></i>antenna suits it</span><span class="lgd"><i style="background:${FIT_C.usable}"></i>usable</span><span class="lgd"><i style="background:${FIT_C.poor}"></i>poor</span><span class="mutedc">${small() ? "Tap a band to open it, or HF, VHF, UHF to zoom." : "Click a band to open it. Scroll or click HF, VHF, UHF to zoom."}</span>`;
  put(el, s);
}
{ const box = $("#bmap"); let drag = null;
  const hot = id => { if (MHOT === id) return; MHOT = id; $$("#bsvg .mb").forEach(g => g.classList.toggle("hot", g.dataset.b === id)); $$("#blist .br").forEach(r => r.classList.toggle("hot", r.dataset.b === id)); };
  window.mapHot = hot;
  box.addEventListener("pointermove", e => {
    if (!BCAT || !MR) return; const x = e.clientX - box.getBoundingClientRect().left;
    if (drag) { const d = Math.exp(-(x - drag.x) / (MAP.w - MAP.left - 8) * Math.log(drag.mr[1] / drag.mr[0])), full = mapLimits(); if (Math.abs(x - drag.x) > 4) drag.moved = true; if (drag.moved && drag.mr[0] * d >= full[0] && drag.mr[1] * d <= full[1]) { MR = drag.mr.map(f => f * d); renderMap(); } return; }
    const g = e.target.closest && e.target.closest(".mb"), row = e.target.closest && e.target.closest(".rxrow"), f = mf(x), gl = $("#mguide"); if (gl) { gl.toggleAttribute("hidden", x < MAP.left); gl.setAttribute("x1", x); gl.setAttribute("x2", x); }
    hot(g ? g.dataset.b : null); bandInfo(g && BCAT.bands.find(b => b.id === g.dataset.b), x >= MAP.left ? f : null, row && rxList().find(r => r.id === row.dataset.rx));
  });
  box.addEventListener("pointerleave", () => { if (drag) return; hot(null); bandInfo(); const g = $("#mguide"); if (g) g.setAttribute("hidden", ""); });
  box.addEventListener("pointerdown", e => { if (e.button || !MR || e.target.closest("button")) return; drag = {x: e.clientX - box.getBoundingClientRect().left, mr: MR.slice(), t: e.target}; });
  window.addEventListener("pointerup", () => { if (drag) { const d = drag; drag = null; if (d.moved) box._moved = Date.now(); } });
  box.addEventListener("click", e => {
    if (Date.now() - (box._moved || 0) < 80) return; if (e.target.closest("#mapall")) return mapTo(...mapLimits());
    const a = e.target.closest("[data-ant]"); if (a) return openAnt(a.dataset.ant); const r = e.target.closest(".rxrow"); if (r) return openAnt(r.dataset.rx);
    const g = e.target.closest(".mb"); if (g) return chooseBand(g.dataset.b); const z = e.target.closest(".zone"); if (z) { const [p, q] = z.dataset.z.split("|").map(Number), full = mapLimits(), at = Math.abs(MR[0] - Math.max(p, full[0])) / p < .05 && Math.abs(MR[1] - Math.min(q, full[1])) / q < .05; at ? mapTo(...full) : mapTo(p, q); }
  });
  box.addEventListener("wheel", e => { if (!MR || !e.deltaY && !e.deltaX) return; e.preventDefault(); const f = mf(clamp(e.clientX - box.getBoundingClientRect().left, MAP.left, MAP.w)), full = mapLimits(), pan = Math.abs(e.deltaX) > Math.abs(e.deltaY) ? Math.exp(e.deltaX / MAP.w * Math.log(MR[1] / MR[0])) : 1, k = pan === 1 ? Math.exp(clamp(e.deltaY, -60, 60) * .006) : 1;
    let lo = f * (MR[0] / f) ** k * pan, hi = f * (MR[1] / f) ** k * pan; if (pan !== 1 && (lo < full[0] || hi > full[1])) return; lo = Math.max(full[0], lo); hi = Math.min(full[1], hi); if (hi / lo > 1.03) { MR = [lo, hi]; renderMap(); } }, {passive: false});
}
new ResizeObserver(() => { if ($("#banddlg").open) renderMap(); }).observe($("#bmap"));

// ---------- the list ----------
function spark(v, color){
  if (!v || !v.length) return `<svg class="spark"></svg>`; const top = Math.max(20, ...v), n = v.length, pts = v.map((q, i) => `${(i / (n - 1 || 1) * 96).toFixed(1)},${(26 - clamp(q, 0, top) / top * 24).toFixed(1)}`).join(" ");
  return `<svg class="spark" viewBox="0 0 96 26" preserveAspectRatio="none" aria-hidden="true"><polygon points="0,26 ${pts} 96,26" fill="${color}" fill-opacity=".2"/><polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.3" vector-effect="non-scaling-stroke"/></svg>`;
}
function renderBands(all){
  $$("#b-show button").forEach(b => b.setAttribute("aria-pressed", b.dataset.w === BQ.show)); $$("#b-region button").forEach(b => b.setAttribute("aria-pressed", b.dataset.r === BQ.region));
  if (all) { renderMap(); const s = $("#cr-rx"), v = s.value; put(s, rxList().map(r => `<option value="${r.id}">${esc(r.name)}</option>`).join("") + `<option value="">Don't scan yet</option>`); if ([...s.options].some(o => o.value === v)) s.value = v; }
  renderBandList();
}
function renderBandList(){
  if (!BCAT) return; const box = $("#blist"); if (box.contains(document.activeElement) && document.activeElement.tagName === "SELECT") document.activeElement.blur();
  const q = BQ.q.trim().toLowerCase(), cards = Object.fromEntries((OV && OV.cards || []).map(c => [c.id, c])), num = parseFloat(q);
  const hit = b => [b.label, b.short, b.about, b.group, String(b.lo), String(b.hi)].join(" ").toLowerCase().includes(q) || /^[\d.]+$/.test(q) && b.lo <= num && num <= b.hi;
  const want = b => q ? hit(b) && (BQ.show === "all" || reach(b).length || b.assigned) : (BQ.show === "all" || (BQ.show === "on" ? b.assigned : b.assigned || reach(b).length)) && regionOk(b);
  const L = BCAT.bands.filter(want).sort((a, b) => isSurvey(b) - isSurvey(a) || a.lo - b.lo || a.hi - b.hi); let h = "", zone = null;
  if (focusOn() && !q) h += `<div class="zh">Focus scan</div><div class="br cur" data-b="focus" style="--cc:#e8890c" tabindex="0"><i class="sw"></i><span class="fr">${fmtRange(+META.scan.lo, +META.scan.hi)}</span><span class="nm"><b>Focus range</b><small>Everything else is paused</small></span></div>`;
  for (const b of L) {
    const z = isSurvey(b) ? "Whole range" : (ZONES.find(([, a, c]) => b.lo >= a && b.lo < c) || ZONES[0])[0]; if (z !== zone) { zone = z; const Z = ZONES.find(q => q[0] === z); h += `<div class="zh">${z}${Z ? ` <small>${Z[1] < 1 ? "below" : fmtMHz(Z[1]).replace(".000", "") + " to"} ${Z[2] >= 1000 ? Z[2] / 1000 + " GHz" : Z[2] + " MHz"}</small>` : ""}</div>`; }
    const c = cards[b.id], can = reach(b), who = bandRx(b), af = who && b.antenna[who], off = b.assigned && ["disabled", "absent", "gone"].includes((rxList().find(r => r.id === b.assigned) || {}).state);
    const cost = who && b.cost[who], ct = b.every_s ? `every ${fmtS(b.every_s)}` : cost ? `${cost.measured ? "" : "≈"}${fmtS(cost.s)} a sweep` : "";
    const found = c && c.detections ? `${c.detections} signal${c.detections > 1 ? "s" : ""}` : c && c.sweeps ? "quiet" : "", top = c && (c.top || []).slice(0, 2).map(t => t.label).join(", ");
    h += `<div class="br${b.assigned ? " on" : ""}${b.id === BAND ? " cur" : ""}${off ? " off" : ""}" data-b="${b.id}" style="--cc:${bandColor(b.id)}" tabindex="0">
      <i class="sw"></i><span class="fr">${fmtRange(b.lo, b.hi)}</span>
      <span class="nm"><b>${esc(b.label)}</b>${b.region ? `<em>${b.region}</em>` : ""}<small title="${esc(b.about)}">${b.assigned && found ? `<span class="fnd">${esc(found)}</span>${top ? " · " + esc(top) : ""}` : esc(b.about || b.group)}</small></span>
      ${b.assigned ? spark(c && c.spark, bandColor(b.id)) : `<span class="spark"></span>`}
      <span class="af">${af ? `<i style="background:${FIT_C[af.fit]}"></i><span title="${esc(af.note)}">${af.arm_cm && !af.set_cm ? `set ${Math.round(af.arm_cm)} cm` : FIT_T[af.fit]}</span>` : `<span class="mutedc">${who ? "antenna not set" : ""}</span>`}</span>
      <span class="rx"><select data-band="${b.id}" aria-label="Receiver for ${esc(b.short)}" title="${ct}" ${can.length || b.assigned ? "" : "disabled"}><option value="">${can.length || b.assigned ? "Not scanned" : "Out of reach"}</option>${[...new Set([...can, b.assigned].filter(Boolean))].map(d => `<option value="${d}" ${b.assigned === d ? "selected" : ""}>${esc(rxName(d))}${b.support[d] === "partial" ? " (part of it)" : ""}</option>`).join("")}</select>${b.custom ? `<button class="ibtn" data-del="${b.id}" title="Delete this range" aria-label="Delete this range">${icon("x")}</button>` : ""}</span></div>`;
  }
  put(box, h || `<div class="none"><b>${q ? "No band matches" : "No band is being scanned"}</b><p>${q ? "Search looks at names, uses and frequencies." : "Choose Available, then give a band a receiver."}</p></div>`);
}
{ const L = $("#blist"), id = e => { const r = e.target.closest(".br"); return r && r.dataset.b; };
  L.addEventListener("click", async e => {
    const d = e.target.closest("[data-del]");
    if (d) { const b = BCAT.bands.find(x => x.id === d.dataset.del); if (!confirm(`Delete the range “${b.label}”? Its receiver stops scanning it; data already recorded stays until it ages out.`)) return;
      try { await postJSON("/api/custom-range/delete", {key: b.id}); await loadCat(); await refreshLive(); renderBands(true); bmsg(`Deleted ${b.label}.`); } catch(err) { bmsg("Couldn't delete it: " + err.message, true); } return; }
    if (e.target.closest("select")) return; const b = id(e); if (b) chooseBand(b);
  });
  L.addEventListener("keydown", e => { if (e.key === "Enter" && e.target.classList.contains("br")) chooseBand(id(e)); });
  L.addEventListener("mouseover", e => { const b = id(e); mapHot(b || null); const c = b && BCAT.bands.find(x => x.id === b); if (c) bandInfo(c); }); L.addEventListener("mouseleave", () => { mapHot(null); bandInfo(); });
  L.addEventListener("change", async e => {
    const s = e.target.closest("select[data-band]"); if (!s) return; const b = BCAT.bands.find(x => x.id === s.dataset.band), to = s.value; s.disabled = true; bmsg("Saving…");
    try { const r = await postJSON("/api/hw/config", {device: to || b.assigned, key: "bands", value: {band: b.id, on: !!to}}); await loadCat(); s.blur(); renderBands(true); refreshLive(); bmsg(to ? `${b.short}: scanned by the ${rxName(to)} from its next cycle.${r.note && r.note.includes("·") ? " " + r.note.split("· ").slice(1).join("· ") : ""}` : `${b.short}: no longer scanned.`); }
    catch(err) { bmsg("Couldn't change it: " + err.message, true); s.disabled = false; }
  }); }
function chooseBand(id){ if (!bandOf(id)) return; $("#banddlg").close(); setBand(id); setView("charts"); }
$("#bq").addEventListener("input", e => { BQ.q = e.target.value; renderBandList(); });
$("#bq").addEventListener("keydown", e => { if (e.key === "Enter") { const r = $("#blist .br"); if (r) chooseBand(r.dataset.b); } });
$("#b-show").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { BQ.show = b.dataset.w; MR = null; renderBands(true); } });
$("#b-region").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { BQ.region = b.dataset.r; store.set("region", BQ.region); renderBands(true); } });
$("#cr-add").onclick = async () => {
  const body = {label: $("#cr-label").value, lo: parseFloat($("#cr-lo").value), hi: parseFloat($("#cr-hi").value), receiver: $("#cr-rx").value || null}; if (!(body.lo < body.hi)) return bmsg("Enter From and To in MHz, From lower than To.", true);
  $("#cr-add").disabled = true; bmsg("Adding…");
  try { const r = await postJSON("/api/custom-range", body); ["#cr-label", "#cr-lo", "#cr-hi"].forEach(k => $(k).value = ""); await loadCat(); await refreshLive(); renderBands(true); bmsg(`Added “${r.band.label}”${body.receiver ? ": scanning starts with the next cycle" : ""}.`); }
  catch(err) { bmsg("Couldn't add it: " + err.message, true); } $("#cr-add").disabled = false;
};
