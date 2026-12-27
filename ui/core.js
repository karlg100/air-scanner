// State and helpers shared by the page's scripts. They are plain scripts, loaded in the order index.html lists them,
// and share one scope: no build step, nothing to install.
const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const esc = t => String(t ?? "").replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"}[c]));
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));
const icon = id => `<svg class="ic"><use href="#i-${id}"/></svg>`;
// Replace an element's content only when it changed, so lists don't flicker, lose their hover or jump on every poll.
function put(el, html){ if (el && el._html !== html) { el._html = html; el.innerHTML = html; return true; } return false; }

// ---------- settings kept in this browser ----------
const store = {
  get(k, d){ try { const v = localStorage.getItem("airscan." + k); return v == null ? d : v; } catch(e) { return d; } },
  set(k, v){ try { localStorage.setItem("airscan." + k, v); } catch(e) {} },
  json(k, d){ try { return JSON.parse(localStorage.getItem("airscan." + k)) ?? d; } catch(e) { return d; } },
};

// ---------- server ----------
async function j(u){ const r = await fetch(u); if (!r.ok) throw new Error((await r.text().catch(() => "")).slice(0, 200) || u + " " + r.status); return r.json(); }
async function postJSON(u, body){
  const r = await fetch(u, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const t = await r.json().catch(() => ({}));
  if (!r.ok || t.error) throw new Error(t.error || r.status);
  return t;
}
// Polling only while the page is visible: a tab left open in the background would otherwise keep the Pi busy
// rebuilding charts nobody sees. Coming back refreshes everything at once.
const POLLS = [];
const every = (fn, ms) => { POLLS.push(fn); return setInterval(() => { if (!document.hidden) fn(); }, ms); };
document.addEventListener("visibilitychange", () => { if (!document.hidden) POLLS.forEach((fn, i) => setTimeout(fn, 50 * i)); });

// ---------- colours ----------
let CSSV = {};
const css = v => CSSV[v] || (CSSV[v] = getComputedStyle(document.documentElement).getPropertyValue(v).trim());
const isDark = () => css("--dark") === "1";
const rgba = (hex, a = 1) => `rgba(${parseInt(hex.slice(1, 3), 16)},${parseInt(hex.slice(3, 5), 16)},${parseInt(hex.slice(5, 7), 16)},${a})`;
const inkOn = h => 0.299 * parseInt(h.slice(1, 3), 16) + 0.587 * parseInt(h.slice(3, 5), 16) + 0.114 * parseInt(h.slice(5, 7), 16) > 150 ? "#111" : "#fff";

// a band's colour, lightened on the dark theme when it would sink into the background
const tone = h => { if (!h || !isDark()) return h; const c = [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16)), l = .299 * c[0] + .587 * c[1] + .114 * c[2]; return l >= 95 ? h : "#" + c.map(v => Math.round(v + (255 - v) * (95 - l) / 170).toString(16).padStart(2, "0")).join(""); };

// ---------- time ----------
let META = null, SKEW = 0;                                   // SKEW: the Pi's clock minus this browser's
const nowS = () => Date.now() / 1000 + SKEW;
const KEEP_S = 14 * 86400;                                   // the database keeps 14 days
const hm = {hour: "2-digit", minute: "2-digit", hour12: false};
const fmtT = t => new Date(t * 1000).toLocaleTimeString([], {...hm, second: SPAN <= 3600 ? "2-digit" : undefined});
const fmtD = t => new Date(t * 1000).toLocaleString([], {weekday: "short", ...hm});
const fmtS = s => s == null ? "–" : s < 0.1 ? "<0.1 s" : s < 1 ? s.toFixed(1) + " s" : s < 90 ? Math.round(s) + " s" : s < 5400 ? Math.round(s / 60) + " min" : s < 172800 ? (s / 3600).toFixed(1) + " h" : Math.round(s / 86400) + " days";
const agoT = t => t ? fmtS(Math.max(0, nowS() - t)) + " ago" : "never";
const tstr = t => t ? new Date(t * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"}) : "–";
const RANGE_NAME = {900: "15 min", 3600: "1 h", 21600: "6 h", 86400: "24 h", 604800: "7 days"};
// The window every chart and list shows: SPAN seconds ending at TEND, or at the present when TEND is null (live).
let SPAN = +store.get("span", 3600) || 3600, TEND = null;
if (!RANGE_NAME[SPAN]) SPAN = 3600;
const isLive = () => TEND == null;
const win = () => { const t1 = TEND ?? nowS(); return [t1 - SPAN, t1]; };
const winQ = () => { if (isLive()) return `seconds=${Math.round(SPAN)}`; const [a, b] = win(); return `t0=${a.toFixed(1)}&t1=${b.toFixed(1)}`; };
const spanName = s => RANGE_NAME[Math.round(s)] || fmtS(s);
const winLabel = () => { if (isLive()) return "last " + spanName(SPAN); const [a, b] = win(); return `${fmtD(a)} – ${b - a > 43200 ? fmtD(b) : new Date(b * 1000).toLocaleTimeString([], hm)}`; };

// ---------- frequencies ----------
const fmtMHz = f => f < 30 ? +(f * 1000).toFixed(1) + " kHz" : (+f).toFixed(f >= 1000 ? 0 : 3).replace(/\.0+$|(\.\d*?)0+$/, "$1") + " MHz";
const fmtF = (lo, hi) => (hi - lo) < 3 ? `${((lo + hi) / 2).toFixed(hi - lo < 0.1 ? 3 : 1)} MHz` : `${lo.toFixed(0)}–${hi.toFixed(0)} MHz`;
const trim = (x, dp) => String(+(+x).toFixed(dp));
const fmtRange = (lo, hi) => hi < 3 ? `${trim(lo * 1000, 1)}–${trim(hi * 1000, 1)} kHz` : `${trim(lo, 2)}–${trim(hi, 2)} MHz`;

// ---------- bands ----------
const FALLBACK = "#64748b";
const bandOf = id => META && META.bands ? META.bands[id] : null;
const bandColor = id => tone((bandOf(id) || {}).color || (id === "focus" ? "#e8890c" : FALLBACK));
const focusOn = () => !!(META && META.scan && META.scan.mode === "focus" && bandOf("focus"));
const assignOf = id => id === "focus" ? null : (META && META.assign || {})[id] || null;
const rxName = id => ((META && META.receivers || {})[id] || {}).name || id;
let BAND = store.get("band", "");
// bands being scanned, lowest frequency first: what the arrows step through
function scanned(){
  if (!META) return [];
  const ids = Object.keys(META.bands).filter(b => b !== "focus" && assignOf(b) && !/survey$/.test(b)).sort((a, b) => bandOf(a).f_lo - bandOf(b).f_lo);
  return focusOn() ? ["focus", ...ids] : ids;
}
// approx dBm where the modem layer has calibrated the band (see /api/meta bands[].dbm_offset), else relative dB
const dbmOff = b => { const B = bandOf(b); return B && B.dbm_offset != null ? B.dbm_offset : null; };
const lv = (b, v) => v + (dbmOff(b) || 0);
const unit = b => dbmOff(b) == null ? "dB" : "dBm≈";

// ---------- channels that can be marked on a band's charts ----------
const ALL_CH = Array.from({length: 13}, (_, i) => i + 1);
const PRESETS = {US: [1, 6, 11], EU: [1, 5, 9, 13], All: ALL_CH, None: []};
const CH5 = [36,40,44,48,52,56,60,64,100,104,108,112,116,120,124,128,132,136,140,144,149,153,157,161,165,169,173,177];
const FC5 = c => 5000 + 5 * c, DFS5 = new Set([52,56,60,64,100,104,108,112,116,120,124,128,132,136,140,144]);
const UNII5 = [["UNII-1", 36, 48], ["UNII-2A", 52, 64], ["UNII-2C", 100, 144], ["UNII-3", 149, 165], ["UNII-4", 169, 177]];
const BLOCK5 = {40: [36,44,52,60,100,108,116,124,132,140,149,157,165,173].map(a => [a, a + 4]),
                80: [[36,48],[52,64],[100,112],[116,128],[132,144],[149,161],[165,177]], 160: [[36,64],[100,128],[149,177]]};
const DECT_CH = [...Array.from({length: 10}, (_, i) => ({k: "deu" + (9 - i), eu: true, f: 1881.792 + 1.728 * i, lab: String(9 - i)})),
                 ...Array.from({length: 5}, (_, i) => ({k: "dus" + (i + 1), eu: false, f: 1921.536 + 1.728 * i, lab: String(i + 1)}))];
// Hand-picked so neighbouring (overlapping) channels never share a hue family.
const PAL = {1:"#14b8a6",2:"#e11d48",3:"#f59e0b",4:"#6366f1",5:"#84cc16",6:"#ec4899",7:"#0ea5e9",8:"#f97316",9:"#8b5cf6",10:"#22c55e",11:"#ca8a04",12:"#64748b",13:"#b45309",
             dect_eu:"#7c3aed", dect_us:"#c026d3"};
const P5 = ["#0d9488","#e11d48","#2563eb","#d97706","#7c3aed","#16a34a","#db2777","#0891b2"], N41_COLORS = ["#0369a1","#0891b2","#1d4ed8","#0f766e","#4338ca"];
// Marked channels, per browser. Keys: 1-13, w36 (5 GHz), dect_eu / deu4, c:<carrier>, r<region code>.
let ENABLED = new Set(store.json("channels", PRESETS.US));
const saveCh = () => store.set("channels", JSON.stringify([...ENABLED]));
let WIDTH = store.get("width", "20"), W5 = store.get("w5", "80");
let N41C = store.json("n41", []).filter(c => c && c.id && c.lo < c.hi);      // carriers the viewer added
const saveN41 = () => store.set("n41", JSON.stringify(N41C));
function chSpan(ch){            // occupied span at the chosen width. 40+ = primary and channel N+4; 40- = primary and N-4
  const fc = 2407 + 5 * ch;
  if (WIDTH === "40+") return {lo: fc - 10, hi: fc + 30, label: ch + "+", valid: ch + 4 <= 13};
  if (WIDTH === "40-") return {lo: fc - 30, hi: fc + 10, label: ch + "−", valid: ch - 4 >= 1};
  return {lo: fc - 10, hi: fc + 10, label: String(ch), valid: true};
}
const span5 = c => W5 === "20" ? [c, c] : (BLOCK5[W5] || []).find(([a, b]) => a <= c && c <= b) || [c, c];
function n41Carriers(){
  const user = N41C.map((c, i) => ({...c, src: "user", color: N41_COLORS[i % 5]}));
  const det = ((CLS.n41 || {}).detections || []).filter(d => d.kind === "cell").map((d, i) => {
    const lo = Math.round(d.lo), hi = Math.round(d.hi);
    return {id: `det${lo}-${hi}`, lo, hi, label: `${hi - lo} MHz @${Math.round((lo + hi) / 2)}`, src: "detected", color: N41_COLORS[(i + N41C.length) % 5]};
  });
  return [...user, ...det.filter(d => !user.some(u => Math.abs(u.lo - d.lo) < 3 && Math.abs(u.hi - d.hi) < 3))];
}
// The chips a band offers: [{k, label, title, color, lo, hi, codes}]. codes: its noise-floor series in /api/metrics.
function channelsOf(b){
  const B = bandOf(b); if (!B) return [];
  if (b === "wifi") return ALL_CH.map(c => { const s = chSpan(c); return {k: c, label: String(c), mark: s.label, title: `Channel ${c}, ${2407 + 5 * c} MHz`, color: PAL[c], lo: s.lo, hi: s.hi, dashed: !s.valid, codes: [c], eu: c > 11}; });
  if (b === "wifi5") return CH5.map((c, i) => { const [a, z] = span5(c); return {k: "w" + c, label: String(c), mark: a === z ? String(c) : `${a}–${z}`, title: `Channel ${c}, ${FC5(c)} MHz${DFS5.has(c) ? " (DFS: shared with radar)" : ""}`,
    color: P5[i % P5.length], lo: FC5(a) - 10, hi: FC5(z) + 10, codes: [1000 + c], dfs: DFS5.has(c)}; });
  if (b === "dect") return [{k: "dect_eu", label: "EU", mark: "EU DECT", title: "EU DECT, 1880–1900 MHz", color: PAL.dect_eu, lo: 1880, hi: 1900, codes: [101]}, {k: "dect_us", label: "US", mark: "US DECT 6.0", title: "US DECT 6.0, 1920–1930 MHz", color: PAL.dect_us, lo: 1920, hi: 1930, codes: [102]},
    ...DECT_CH.map(c => ({k: c.k, label: (c.eu ? "EU " : "US ") + c.lab, title: `${c.f.toFixed(3)} MHz`, color: c.eu ? PAL.dect_eu : PAL.dect_us, lo: c.f - 0.864, hi: c.f + 0.864, codes: []}))];
  if (b === "n41") return n41Carriers().map(c => ({k: "c:" + c.id, label: c.label, title: `${c.lo}–${c.hi} MHz${c.src === "detected" ? ", found by the scanner" : ""}`, color: c.color, lo: c.lo, hi: c.hi, codes: [141], user: c.src === "user"}));
  if (b === "focus") return [];
  const rs = Object.entries(B.regions || {});
  return rs.map(([code, r]) => ({k: "r" + code, label: r[0], title: fmtRange(r[1], r[2]), color: B.color || FALLBACK, lo: r[1], hi: r[2], codes: [+code]}));
}
const marksFor = b => channelsOf(b).filter(c => ENABLED.has(c.k));

// ---------- numbers packed as base64: one byte per value, half-dB steps, 255 = no data ----------
function unpack(b64){ const s = atob(b64), a = new Uint8Array(s.length); for (let i = 0; i < s.length; i++) a[i] = s.charCodeAt(i); return a; }
const dec = b64 => Float32Array.from(unpack(b64), q => q === 255 ? NaN : q / 2);

// ---------- dialogs and pop-ups ----------
$$("dialog").forEach(d => d.addEventListener("click", e => {
  if (e.target.closest("[data-close]")) return d.close();
  const r = d.getBoundingClientRect();                      // a click on the dimmed page behind closes it
  if (e.target === d && (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom)) d.close();
}));
const anyDialog = () => !!document.querySelector("dialog[open]");
function placePop(pop, x, y){
  pop.hidden = false; const w = pop.offsetWidth, h = pop.offsetHeight;
  pop.style.left = clamp(x, 8, innerWidth - w - 8) + "px";
  pop.style.top = (y + h + 8 < innerHeight ? y : Math.max(8, innerHeight - h - 8)) + "px";
}
// two clicks for anything that changes what the scanner does: the first arms the button
function armed(btn, text, ms = 5000){
  if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.label; btn.classList.remove("arm"); return true; }
  btn.dataset.armed = 1; btn.dataset.label = btn.textContent; btn.textContent = text; btn.classList.add("arm");
  setTimeout(() => { if (btn.dataset.armed) { delete btn.dataset.armed; btn.textContent = btn.dataset.label; btn.classList.remove("arm"); } }, ms);
  return false;
}

// ---------- which page is showing ----------
const PAGED = "(max-width:599px), (max-width:860px) and (max-height:699px)";     // too small for charts and side panel at once: the panel is a page
let VIEW = "charts";
const VIEW_HASH = {dec: "#decoded", safety: "#safety", walkies: "#walkies", media: "#media", rec: "#pictures"};
if (location.hash === "#recordings") history.replaceState(null, "", "#pictures");      // the page's old address
const VIEW_OPEN = {};                                        // view -> function run when it opens
function setView(v, fromHash){
  if (v === "signals" && !matchMedia(PAGED).matches) v = "charts";
  VIEW = v; document.body.dataset.view = v;
  $("#v-charts").hidden = !(v === "charts" || v === "signals");
  for (const k of ["dec", "safety", "walkies", "media", "rec"]) $("#v-" + k).hidden = v !== k;
  $$("#views button").forEach(b => b.setAttribute("aria-current", b.dataset.v === v ? "page" : "false"));
  if (!fromHash) { const h = VIEW_HASH[v] || (BAND ? "#band-" + BAND : ""); if (location.hash !== h) history.pushState(null, "", h || location.pathname); }
  if (VIEW_OPEN[v]) VIEW_OPEN[v]();
}
$("#views").addEventListener("click", e => { const b = e.target.closest("button"); if (b) setView(b.dataset.v); });
function fromHash(){
  const h = location.hash, v = Object.keys(VIEW_HASH).find(k => VIEW_HASH[k] === h), m = h.match(/^#(?:band|full)-(\w+)$/);
  if (m && bandOf(m[1]) && m[1] !== BAND) setBand(m[1], true);
  setView(v || "charts", true);
}
window.addEventListener("popstate", fromHash);
