// The side panel: what the charts show, in words. Signals identified, packets decoded, networks and Bluetooth devices
// heard, noise floor per channel and event tags, all for the same band and the same window of time as the charts.
let RAW = null, BLE = null, MODEM = null, AIRF = null, TR = null, TAB = store.get("tab", "signals");
const CONF = {radio: "radio ✓", decoded: "decoded ✓"}, CONF_WHY = {radio: "Confirmed by a receiver's own Wi-Fi radio (decoded, checksum-verified beacons)", decoded: "Decoded from the radio signal, checksum-verified", high: "Shape, timing and place all fit", likely: "Most of the evidence fits", possible: "A guess from its shape"};
const confTag = c => `<span class="conf ${c}" title="${esc(CONF_WHY[c] || "")}">${CONF[c] || c}</span>`;
const MEDIA_ICON = {audio: "♪", pictures: "▣", video: "TV"};
function playBtn(md){                                        // a detection's media tag (media.py): how to play or decode it
  if (!md || !md.playable) return "";
  const txt = md.mode === "iq" ? "Record pass" : md.decoder ? (md.decoder === "wefax" ? "▶ Fax" : "▶ SSTV") : "▶ Listen";
  return `<button class="playb" data-play="${md.mhz}" data-mode="${md.mode || "auto"}" data-dec="${md.decoder || ""}" title="${esc(md.label)} · ${esc(md.what)}${md.decoder && md.mode !== "iq" ? " · plays and decodes the pictures" : ""}">${txt}</button>`;
}
// A still picture from analog video (videostill.py): the ESP32-C5 records a quarter second and the Pi looks for TV lines in it
const canStill = f => rxList().some(x => x.gapfree && x.ranges.some(q => q[0] <= f && f <= q[1]));
const stillBtn = d => { const f = (d.lo + d.hi) / 2; return canStill(f) && (d.media && d.media.type === "video" || d.kind === "wideband" || d.kind === "unknown_burst" && d.hi - d.lo > 3) ? `<button class="btn sm" data-still="${f.toFixed(3)}" title="Record a quarter second and try to make a picture of it. Works for analog cameras and drones, not for digital video">Try for a picture</button>` : ""; };
async function takeStill(f){ const r = await postJSON("/api/video/still", {mhz: +f.toFixed(3), by: "page"}); IQOPEN.add(r.id); showTab("signals", true); refreshIQ(); }
document.addEventListener("click", async e => {
  const b = e.target.closest("[data-still]"); if (!b) return; e.stopPropagation(); e.preventDefault();
  const was = b.textContent; b.disabled = true; b.textContent = "Starting…";
  try { await takeStill(+b.dataset.still); unpin(); } catch(err) { b.textContent = "Failed: " + err.message; await new Promise(r => setTimeout(r, 4000)); }
  b.disabled = false; b.textContent = was;
}, true);
document.addEventListener("click", e => {
  const b = e.target.closest("[data-play]"); if (!b) return; e.stopPropagation(); e.preventDefault();
  if (b.dataset.mode === "iq") return setView("rec");
  listenStart(+b.dataset.play, b.dataset.mode, false, b.dataset.dec || null);
}, true);
const seen = d => d.t0 && d.t1 ? `${d.t0 <= win()[0] + 90 ? "since " + fmtT(d.t0) : fmtT(d.t0)}${isLive() && d.t1 > nowS() - Math.max(180, SPAN / 12) ? ", still there" : " – " + fmtT(d.t1)}` : "";
const detDetailsHTML = d => `<b>${esc(d.label)}</b> ${confTag(d.confidence)}<div class="mutedc">${fmtF(d.lo, d.hi)}${d.t0 ? " · " + seen(d) : ""}</div><div class="why">${esc(d.evidence)}</div>${d.media ? `<div class="why">${MEDIA_ICON[d.media.type]} ${esc(d.media.label)} · ${esc(d.media.what)} ${playBtn(d.media)}</div>` : ""}`;

// ---------- tabs ----------
const TABS_FOR = {nets: b => b === "wifi" || b === "wifi5" || b === "focus" && bandOf("focus") && fullWin("focus")[0] > 2390, floor: b => trendKeys(b).length || b === "wifi" || b === "wifi5"};
const tabOk = t => !TABS_FOR[t] || TABS_FOR[t](BAND);
function showTab(t, reveal){
  if (reveal) { if (matchMedia(PAGED).matches) { if (t !== "signals" || !AIRF) setView("signals"); } else sideOpen(true); }
  TAB = t; const cur = tabOk(t) ? t : "signals"; store.set("tab", t);
  $$("#tabs button").forEach(b => { b.hidden = !tabOk(b.dataset.t); b.setAttribute("aria-selected", b.dataset.t === cur); });
  $$(".pane").forEach(p => p.hidden = p.id !== "pane-" + cur); refreshTab();
}
const curTab = () => tabOk(TAB) ? TAB : "signals";
$("#tabs").addEventListener("click", e => { const b = e.target.closest("button"); if (b) showTab(b.dataset.t); });
function sideOpen(on){ document.body.classList.toggle("noside", !on); $("#sidebtn").setAttribute("aria-pressed", on); store.set("side", on ? "1" : "0"); if (on) refreshTab(); }
$("#sidebtn").onclick = () => sideOpen(document.body.classList.contains("noside"));
const sideShown = () => VIEW === "signals" || VIEW === "charts" && !document.body.classList.contains("noside") && !matchMedia(PAGED).matches;
async function refreshTab(){
  if (!sideShown() || !BAND) return; const t = curTab(), q = winQ(), b = BAND;
  try {
    if (t === "signals") refreshIQ();
    if (t === "decoded") { const [r] = await Promise.all([j(`/api/rawcap?${q}`), loadBandDecoded()]); if (b === BAND) { RAW = r; renderDecodedTab(); } }
    if (t === "nets") { const [m, l] = await Promise.all([j(`/api/modem?${q}`), b === "wifi" ? j(`/api/ble?${q}`) : null]); MODEM = m; BLE = l; if (b === BAND) renderNets(); }
    if (t === "floor") { const ks = trendKeys(b); const r = ks.length ? await j(`/api/metrics?${q}&buckets=300&ch=${ks.map(k => k.code).join(",")}`) : {series: {}}; if (b === BAND) { TR = r; drawTrend(); } }
    if (t === "events") renderEventList();
  } catch(e) { console.error(e); }
}

// ---------- signals ----------
async function refreshBoxes(){
  const b = BAND, q = winQ(); if (!b) return;
  try { const r = await j(`/api/classify_timeline?band=${b}&${q}`); TL[b] = r; if (b === BAND) { renderAir(); drawOver(); } } catch(e) {}
}
async function refreshTags(){
  const b = BAND; if (!b || !isLive()) return;
  try { const r = await j(`/api/classify?band=${b}&seconds=${b === "wifi" || b === "focus" ? 120 : 300}`); CLS[b] = r; if (b === "n41") renderChips(); if (b === BAND) drawOver(); } catch(e) {}
}
function signalList(){
  const rank = {decoded: 0, radio: 0, high: 1, likely: 2, possible: 3}, L = TL[BAND], [a, z] = fWin(), m = new Map(); if (!L) return null;
  for (const d of L.boxes || []) {
    if (d.hi < a || d.lo > z) continue;
    const k = boxKey(d), e = m.get(k); if (!e) { m.set(k, {...d, band: BAND}); continue; }
    if (d.t1 >= e.t1) e.evidence = d.evidence;
    e.t0 = Math.min(e.t0, d.t0); e.t1 = Math.max(e.t1, d.t1); if (rank[d.confidence] < rank[e.confidence]) e.confidence = d.confidence;
  }
  return [...m.values()].sort((p, q) => rank[p.confidence] - rank[q.confidence] || (q.t1 - q.t0) - (p.t1 - p.t0) || p.lo - q.lo);
}
let DETS = [];
function renderAir(){
  const all = signalList(), f = AIRF && AIRF.band === BAND ? AIRF.f : null, tol = Math.max(.5, (fWin()[1] - fWin()[0]) * .004), B = bandOf(BAND);
  DETS = (all || []).filter(d => f == null || d.lo <= f + Math.min(tol, .5) && d.hi >= f - Math.min(tol, .5));
  const af = $("#airfocus"); af.hidden = f == null; if (f != null) put(af, `<span>At <b>${f.toFixed(fDp())} MHz</b></span><span class="ab">${rxList().some(r => r.streams && r.ranges.some(q => q[0] <= f && f <= q[1])) ? `<button class="btn sm" data-lis="${f.toFixed(4)}">Listen</button>` : ""}<button class="btn sm" data-all>Show all</button></span>`);
  const n = $('#tabs [data-t="signals"]'); put(n, `Signals${all && all.length ? ` <i>${all.length}</i>` : ""}`);
  put($("#dets"), DETS.length ? DETS.map((d, i) => `<div class="det${PIN && PIN.key === boxKey(d) ? " on" : ""}" data-i="${i}" tabindex="0"><i style="background:${d.color}"></i><div><div class="dt"><b>${esc(d.label)}</b>${confTag(d.confidence)}</div>
      <div class="mutedc">${fmtF(d.lo, d.hi)} · ${seen(d)}${d.src_band ? " · found in " + esc((bandOf(d.src_band) || {}).short || d.src_band) : ""}</div><div class="ev">${esc(d.evidence)}</div>${d.media ? `<div class="md"><span class="mtag ${d.media.type}" title="${esc(d.media.what)}">${MEDIA_ICON[d.media.type]} ${esc(d.media.label)}</span>${playBtn(d.media)}</div>` : ""}</div></div>`).join("")
    : !all ? `<div class="none"><span class="spin"></span> Analysing…</div>`
    : `<div class="none"><b>Nothing identified ${f != null ? "at this frequency" : "in this window"}</b><p>${f != null ? "" : poorAnt() || (B && assignOf(BAND) ? "Weak or unusual signals still show on the waterfall." : "")}</p></div>`);
}
function poorAnt(){ const b = BCAT && BCAT.bands.find(x => x.id === BAND), a = b && b.assigned && b.antenna[b.assigned]; return a && a.fit === "poor" ? `The antenna is probably why: ${esc(a.note)}. <a href="#" data-openant="${esc(b.assigned)}">Antennas</a>` : ""; }
document.addEventListener("click", e => { const a = e.target.closest("[data-openant]"); if (a) { e.preventDefault(); openAnt(a.dataset.openant); } });
$("#airfocus").addEventListener("click", e => { if (e.target.closest("[data-all]")) { AIRF = null; renderAir(); drawOver(); } const l = e.target.closest("[data-lis]"); if (l) openListen(+l.dataset.lis); });
{ const L = $("#dets"), of = e => { const r = e.target.closest(".det"); return r && DETS[+r.dataset.i]; };
  L.addEventListener("mouseover", e => { const d = of(e); if (d) { HILITE = {band: BAND, lo: d.lo, hi: d.hi, color: d.color}; drawOver(); } });
  L.addEventListener("mouseleave", () => { const p = PIN && DETS.find(d => boxKey(d) === PIN.key); HILITE = p ? {band: BAND, lo: p.lo, hi: p.hi, color: p.color} : null; drawOver(); });
  const pick = e => { const d = of(e); if (!d) return; if (PIN && PIN.key === boxKey(d)) return unpin();
    const full = fWin(); if (d.lo < full[0] || d.hi > full[1]) { delete ZOOM[BAND]; zoomChip(); } if (VIEW === "signals") setView("charts"); requestAnimationFrame(() => pin(d)); };
  L.addEventListener("click", pick); L.addEventListener("keydown", e => { if (e.key === "Enter") pick(e); }); }

// ---------- decoded packets ----------
const FMT_COL = {"802.11ax (HE)": "#16a34a", "802.11ac (VHT)": "#0d9488", "802.11n (HT)": "#2563eb", "802.11a/g (legacy OFDM)": "#f59e0b",
                 "802.11a (legacy OFDM)": "#f59e0b", "802.11b (DSSS)": "#a855f7"};
function invLine(inv){
  const e = Object.entries(inv || {}).sort((a, b) => b[1] - a[1]);
  return e.length ? `<div class="inv">Bursts seen in captures: ${e.map(([k, n]) => `${esc(k)} <b>${n}</b>`).join(" · ")}</div>` : "";
}
function wifiDecodedHtml(W, five){
  const n = W.packets; let h = "";
  if (!W.captures) return `<span class="mutedc">No ${five ? "5 GHz " : ""}Wi-Fi captures decoded yet.</span>`;
  {
    const f = Object.entries(W.formats).sort((a, b) => b[1] - a[1]);
    h += `<p class="decsum"><b>${n}</b> packet headers decoded from ${W.captures} captures${W.last ? ` · last ${tstr(W.last)}` : ""}</p>`;
    if (n) h += `<div class="bar100">${f.map(([k, c]) => `<i style="width:${100 * c / n}%;background:${FMT_COL[k] || "#94a3b8"}" title="${esc(k)}: ${c}"></i>`).join("")}</div>
      <div class="declegend">${f.map(([k, c]) => `<span><b style="background:${FMT_COL[k] || "#94a3b8"}"></b>${esc(k)} ${Math.round(100 * c / n)}%</span>`).join("")}</div>`;
    const rates = Object.entries(W.rates).sort((a, b) => b[1] - a[1]).slice(0, 8);
    if (rates.length) h += `<div class="inv" style="margin-top:0">Rates: ${rates.map(([k, c]) => `${esc(k)} <b>${c}</b>`).join(" · ")}</div>`;
    if (W.colors.length) h += `<div style="margin-top:6px;font-size:12.5px">11ax BSS colours (each network's own tag): ${W.colors.map(c => `<span class="colorchip" title="channels ${c.channels.join(", ")} · ${c.uplink} uplink">#${c.color} × ${c.count}</span>`).join("")}</div>`;
    const ss = W.ssids;
    if (ss.length) h += `<table class="tbl" style="margin-top:8px"><tr><th>network (SSID)</th><th>AP</th><th>#</th></tr>` +
      ss.slice(0, 8).map(e => `<tr><td>${esc(e.ssid)}<br><span class="mutedc">ch ${e.channel} · ${esc(e.bssid || "")}</span></td><td>${esc(e.ap || "–")}</td><td>${e.count}</td></tr>`).join("") + `</table>`;
    const macs = W.macs.filter(m => m.count > 0).slice(0, 10);
    if (macs.length) h += `<table class="tbl" style="margin-top:8px"><tr><th>address heard (checksum-valid frames)</th><th>#</th></tr>` +
      macs.map(m => `<tr><td><span class="mono">${esc(m.mac)}</span>${m.label ? ` · <b>${esc(m.label)}</b>` : ""}<br><span class="mutedc">${m.roles.map(r => ({bssid: "network ID", ta: "sender", ra: "receiver"})[r]).join(", ")} · ch ${m.channels.join("/")}</span></td><td>${m.count}</td></tr>`).join("") + `</table>`;
    const fr = Object.entries(W.frames).sort((a, b) => b[1] - a[1]);
    if (fr.length) h += `<div class="inv">Frame types: ${fr.map(([k, c]) => `${esc(k)} <b>${c}</b>`).join(" · ")}</div>`;
    if (W.strong_gain_captures) h += `<div class="inv">Every other capture runs at lower gain so very strong packets ${five ? "(an AP nearby)" : "(often this Pi)"} still decode.</div>`;
    if (five) { const bc = Object.entries(W.by_channel).sort((a, b) => b[1] - a[1]);
      if (bc.length) h += `<div class="inv">Headers by channel: ${bc.map(([k, c]) => `ch ${k} <b>${c}</b>`).join(" · ")}</div>`; }
  }
  return h;
}

function renderDecodedTab(){ put($("#decoded"), RAW && RAW.decoded ? decodedHtml(RAW.decoded, BAND) : `<div class="none"><b>Nothing decoded yet</b></div>`); }
function decodedHtml(D, b){
  const inv = k => invLine((D.inventory || {})[k]);
  if (b === "wifi") {
    const Z = D.ieee154; let h = "<h3>Wi-Fi packets</h3>" + wifiDecodedHtml(D.wifi, false) + "<h3>Zigbee, Thread, Matter (802.15.4)</h3>";
    h += Z.pans.length ? `<table class="tbl"><tr><th>network (PAN)</th><th>ch</th><th>#</th></tr>` + Z.pans.map(p => `<tr><td>${esc(p.pan)} · ${esc(p.stack || "802.15.4")}<br><span class="mutedc">${p.addrs.slice(0, 4).map(esc).join(", ")}${p.addrs.length > 4 ? " …" : ""}</span></td><td>${p.channel}</td><td>${p.count}</td></tr>`).join("") + `</table>`
      : `<span class="mutedc">No frames with a valid checksum yet in ${Z.captures} captures (sensors only talk every so often).</span>`;
    return h + rawTests(RAW) + inv("2.4");
  }
  if (b === "wifi5") return "<h3>Wi-Fi packets</h3>" + wifiDecodedHtml(D.wifi5 || {captures: 0}, true) + inv("5") +
    `<div class="inv">Each capture is 0.8 ms of one 20 MHz channel; wide (40/80/160 MHz) packets are caught on their primary channel, whose header announces the full width.</div>`;
  if (b === "dect") {
    const Dd = D.dect; let x = !Dd.captures ? `<span class="mutedc">No DECT captures yet (they run every few minutes while DECT is swept).</span>`
      : Dd.rfpis.length || Dd.packets.length
        ? `<table class="tbl"><tr><th>DECT base station (RFPI)</th><th>carriers</th><th>#</th></tr>` + Dd.rfpis.map(r => `<tr><td class="mono">${esc(r.rfpi)} <span class="mutedc">${r.region}</span></td><td>${r.carriers.join(", ")}</td><td>${r.count}</td></tr>`).join("") + `</table>` +
          `<div class="inv">${Dd.packets.length} DECT bursts with a valid header checksum (base stations and handsets)</div>`
        : `<p class="decsum">No DECT in ${Dd.captures} captures: no base-station or handset sync words found on any of the 15 carriers.</p>`;
    if (Dd.overload) x += `<div class="inv">${Dd.overload} capture(s) showed receiver overload from a strong 2.4 GHz transmitter nearby (not real DECT activity).</div>`;
    return x + inv("dect");
  }
  if (b === "n41") {
    const C = D.cell; let x = !C.captures ? `<span class="mutedc">No n41 captures yet.</span>`
      : `<p class="decsum">${C.nr ? `<b>5G NR confirmed</b> (30 kHz subcarriers) in ${C.nr} capture(s). ` : ""}${C.lte ? `<b>LTE / 15 kHz OFDM</b> in ${C.lte} capture(s). ` : ""}${!C.nr && !C.lte ? `No LTE/5G structure found yet in ${C.captures} captures.` : ""}</p>` +
        `<table class="tbl"><tr><th>slice (16 MHz)</th><th>result</th><th>tries</th></tr>` + C.by_lo.map(e => `<tr><td>${e.lo - 8}–${e.lo + 8} MHz</td><td class="${e.nr || e.lte ? "ok" : "mutedc"}">${e.nr ? "5G NR" : e.lte ? "LTE / NR 15 kHz" : esc(e.last_verdict || "–")}</td><td>${e.tries}</td></tr>`).join("") + `</table>`;
    if (C.overload) x += `<div class="inv">${C.overload} capture(s) showed receiver overload from a strong 2.4 GHz transmitter nearby (not a cellular signal).</div>`;
    return x + inv("n41");
  }
  const g = (D.bands || {})[b], devs = DBAND.band === b ? DBAND.items : [];
  let h = devs.length ? decCards(devs.slice(0, 80)) : "";
  if (!g || !g.captures) return h + (h ? "" : `<div class="none"><b>Nothing decoded in this window</b><p>What a decoder can read here, such as aircraft, station names, weather stations or meters, is listed as it comes in.</p></div>`);
  const outs = Object.entries(g.outputs || {});
  return h + `<h3>Raw captures</h3><p class="decsum">${g.captures} capture(s), last ${agoT(g.last)}.${outs.length ? " Decoded: " + outs.map(([k, n]) => `${esc(k)} <b>${n}</b>`).join(" · ") : " No decoder for this band: bursts are measured and classified by shape."}</p>` + inv(b) + (g.errors ? `<div class="inv">${g.errors} capture(s) had decoder errors</div>` : "");
}
function rawTests(R){                                        // the OFDM and Bluetooth tests run on raw captures
  if (!R) return "";
  const ofdm = Object.values(R.ofdm || {}).sort((a, b) => a.channel - b.channel), ble = Object.values(R.ble || {}).sort((a, b) => a.channel - b.channel), pk = (R.packets || []).slice(0, 8);
  return (ofdm.length ? `<h3>Is it Wi-Fi? <small>OFDM test per channel</small></h3><table class="tbl"><tr><th>ch</th><th>result</th><th>tries</th></tr>` + ofdm.map(o => `<tr><td>${o.channel}</td><td class="${o.verdict.startsWith("OFDM confirmed") ? "ok" : "mutedc"}">${esc(o.verdict)}${o.ax ? " · 802.11ax seen" : ""}</td><td>${o.attempts}</td></tr>`).join("") + `</table>` : "") +
    (ble.length ? `<h3>Bluetooth advertising</h3><table class="tbl"><tr><th>ch</th><th>decoded packets</th><th>tries</th></tr>` + ble.map(b => `<tr><td>${b.channel}</td><td class="${b.packets ? "ok" : "mutedc"}">${b.packets ? b.packets + " (CRC-valid)" : "none caught yet"}</td><td>${b.attempts}</td></tr>`).join("") + `</table>` : "") +
    (pk.length ? `<table class="tbl"><tr><th>time</th><th>ch</th><th>advertiser</th></tr>` + pk.map(p => `<tr><td>${fmtT(p.ts)}</td><td>${p.ch}</td><td>${esc(p.name || p.kind || p.vendor || p.pdu)}${p.name && (p.kind || p.vendor) ? ` <span class="mutedc">(${esc(p.kind || p.vendor)})</span>` : ""}<br><span class="mutedc">${esc(p.pdu)} · ${esc(p.addr)}${p.also_seen_by_scanner ? " · also heard by the Pi's Bluetooth" : ""}</span></td></tr>`).join("") + `</table>` : "");
}

// ---------- networks heard by a receiver's own Wi-Fi radio, and the Pi's Bluetooth ----------
function renderNets(){
  const M = MODEM, five = BAND === "wifi5" || BAND === "focus" && fullWin("focus")[0] > 3000, band = five ? "5" : "2.4"; if (!M) return;
  const [fa, fb] = fWin(), ns = M.networks.filter(n => n.band === band).filter(n => { const f = n.channel <= 14 ? 2407 + 5 * n.channel : FC5(n.channel); return f + 10 >= fa && f - 10 <= fb; });
  const mine = ns.filter(n => n.owner === "mine"), other = ns.filter(n => n.owner !== "mine");
  const row = n => `<div class="net"><div><b>${n.ssid ? esc(n.ssid) : `<span class="mutedc">hidden</span>`}</b>${n.owner === "mine" ? ` <span class="own">${esc(n.ap_name || "yours")}</span>` : n.ap_name || n.ssid_name ? ` <span class="mutedc">${esc(n.ap_name || n.ssid_name)}</span>` : ""}
      <div class="mutedc" title="${esc(n.owner_why || "")}">ch ${n.channel}${n.width ? ` · ${n.width} MHz` : ""}${five && DFS5.has(n.channel) ? " · DFS" : ""}${n.clients ? ` · <span title="${esc((n.client_list || []).map(c => c.addr + (c.label ? " · " + c.label : "") + " · " + c.rssi + " dBm").join("\n"))}">${n.clients} client${n.clients > 1 ? "s" : ""}</span>` : ""}${n.color != null && n.color >= 0 ? ` · <span title="802.11ax BSS colour, the network's own tag">colour ${n.color}</span>` : ""} · <span class="mono">${esc(n.bssid)}</span></div></div>
      <div class="sig" title="${n.rssi} dBm"><b>${n.rssi}</b> dBm<span class="bars">${[-85, -75, -65, -55].map(t => `<i class="${n.rssi >= t ? "on" : ""}"></i>`).join("")}</span><small>${agoT(n.last)}</small></div></div>`;
  const L = M.labels, chs = Object.values(L.by_channel || {}).filter(e => five ? e.channel > 14 : e.channel <= 14), ma = chs.reduce((a, e) => a + e.matched, 0), bu = chs.reduce((a, e) => a + e.bursts, 0);
  put($("#net-wifi"), !ns.length ? `<div class="none"><b>${M.last_survey ? "No networks heard in this window" : "Waiting for the first survey"}</b><p>An ESP32-C5 listens for networks every couple of minutes.</p></div>`
    : `<div class="inv">${mine.length} yours, ${other.length} neighbours'${M.last_survey ? ` · last survey ${agoT(M.last_survey)}` : ""}</div>` + [...mine, ...other].slice(0, 60).map(row).join("") +
      (bu ? `<div class="inv">Raw captures taken while the radio decoded: ${bu} bursts, ${ma} matched to a frame and its sender${L.sources.length ? `: ${L.sources.slice(0, 8).map(s => `${esc(s.name)} <b>${s.bursts}</b>`).join(" · ")}` : ""}</div>` : ""));
  renderZigbee(); renderNetMgr(); initCh5();
  $("#ble-wrap").hidden = BAND !== "wifi"; const B = BLE;
  if (B) put($("#ble"), !B.total ? `<div class="none"><p>No Bluetooth devices heard in this window.</p></div>` : `<p class="decsum"><b>${B.total}</b> addresses · ${B.named} named · about ${Math.round(B.reports_per_min).toLocaleString()} adverts a minute</p><table class="tbl"><tr><th>#</th><th>what</th><th>best</th></tr>` +
    B.groups.slice(0, 20).map(g => `<tr><td>${g.n}</td><td>${esc(g.kind)} <span class="mutedc">· ${esc(g.vendor)}</span>${g.names.length ? `<br><span class="mutedc">${esc(g.names.join(", "))}</span>` : ""}</td><td class="nw">${g.best_rssi} dBm</td></tr>`).join("") + `</table><p class="inv">${esc(B.note || "")}</p>`);
}
function initCh5(){                                          // the first time your APs are known, start with their 5 GHz channels marked
  const O = MODEM && MODEM.owners; if (!O || store.get("ch5init")) return;
  const cs = O.aps.filter(a => a.owner === "mine").flatMap(a => a.channels.filter(c => c > 14)); if (!cs.length) return;
  cs.forEach(c => ENABLED.add("w" + c)); store.set("ch5init", "1"); saveCh(); renderChips(); drawOver();
}
function renderZigbee(){
  const Z = MODEM && MODEM.zigbee, el = $("#net-zigbee"); el.hidden = BAND !== "wifi" || !Z || !!Z.error; if (el.hidden) return;
  const head = `<h3>Zigbee and Thread <small>listen-only, last 6 h</small></h3>`; if (!Z.last_survey) return void put(el, head + `<div class="inv">Waiting for the first 802.15.4 survey (every 5 min).</div>`);
  const ns = Z.networks.filter(n => n.frames >= 2 || n.pan !== "?");
  put(el, head + (ns.length ? ns.slice(0, 20).map(n => `<div class="net"><div><b>${esc(n.stack)}</b> <span class="mono">${esc(n.pan)}</span><div class="mutedc">ch ${n.channel} · ${2405 + 5 * (n.channel - 11)} MHz · <span title="${esc((n.addresses || []).join("\n"))}">${n.devices} address${n.devices === 1 ? "" : "es"}</span> · ${n.frames} frames</div></div><div class="sig"><b>${n.rssi_max}</b> dBm<small>${agoT(n.last)}</small></div></div>`).join("") : `<div class="inv">No 802.15.4 frames decoded.</div>`) +
    `<div class="zch">${Z.channels.map(c => `<span class="${c.frames ? "on" : ""}" title="${c.frames} frames, ${c.acks} ACKs in ${(c.dwell_ms / 1000).toFixed(1)} s listening; energy ${c.ed_med} dBm median, ${c.ed_max} max">${c.channel}<b>${c.frames || "·"}</b></span>`).join("")}</div><div class="inv">Frames per channel 11–26, last survey ${agoT(Z.last_survey)}. Traffic is encrypted: this shows networks and devices, not what they say.</div>`);
}
// ---- which access points and SSIDs are yours, their names, and labels for neighbours ----
async function netLabel(body){ try { await postJSON("/api/netlabel", body); refreshTab(); } catch(e) { alert("Couldn't save: " + e.message); } }
function renderNetMgr(){
  const box = $("#netmgr"), O = MODEM && MODEM.owners; if (!O || !$("#netmgr-wrap").open) return;
  if (box.contains(document.activeElement)) return;          // don't redraw under the cursor
  const own = (o, set) => `<select class="own" aria-label="Whose"><option value="auto"${set ? "" : " selected"}>auto: ${o === "mine" ? "yours" : o === "mixed" ? "partly yours" : "neighbour"}</option><option value="mine"${set && o === "mine" ? " selected" : ""}>yours</option><option value="neighbour"${set && o === "neighbour" ? " selected" : ""}>neighbour</option></select>`;
  put(box, `<p class="inv">${O.pi ? `The Pi is connected to <b>${esc(O.pi.ssid || O.pi.bssid)}</b>, so that network, every AP carrying it, and everything those APs broadcast count as yours.` : `The Pi isn't on Wi-Fi (or its AP hasn't been heard), so nothing is marked as yours automatically.`} “auto” goes back to what the scanner works out.</p><h3>Access points</h3>` +
    O.aps.slice(0, 60).map(a => `<div class="nm-row" data-kind="ap" data-key="${esc(a.ap_id)}" title="${esc(a.why)}"><input class="nm" value="${esc(a.name || "")}" placeholder="${esc(a.auto_name || "name it")}" maxlength="60" aria-label="Name">${own(a.owner, a.set_by_you && a.owner)}<div class="mutedc">${a.ssids.map(esc).join(", ") || "hidden"} · ch ${a.channels.join(", ")} · ${a.rssi ?? "–"} dBm${a.pi ? " · the Pi's" : ""}<br><span class="mono">${a.bssids.slice(0, 3).map(esc).join(" ")}${a.bssids.length > 3 ? ` +${a.bssids.length - 3}` : ""}</span></div></div>`).join("") + `<h3>Network names</h3>` +
    O.ssids.slice(0, 60).map(s => `<div class="nm-row" data-kind="ssid" data-key="${esc(s.ssid)}"><span class="nmt"><b>${esc(s.ssid)}</b>${s.pi ? " · the Pi's" : ""}</span>${own(s.owner, s.set_by_you)}<input class="nm wide" value="${esc(s.name || "")}" placeholder="label" maxlength="60" aria-label="Label"></div>`).join(""));
}
$("#netmgr-wrap").addEventListener("toggle", renderNetMgr);
$("#netmgr").addEventListener("change", e => { const r = e.target.closest("[data-kind]"); if (!r) return; const {kind, key} = r.dataset; e.target.blur(); netLabel(e.target.matches("select") ? {kind, key, owner: e.target.value} : {kind, key, name: e.target.value}); });

// ---------- noise floor ----------
function trendKeys(b){ const seen = new Set(), out = []; if (b === "focus") return [{code: 900, label: "Focus range", color: "#e8890c"}];
  for (const c of marksFor(b)) for (const code of c.codes) if (!seen.has(code)) { seen.add(code); out.push({code, label: b === "wifi" || b === "wifi5" ? "Ch " + c.label : code === 141 ? "Band 41" : c.mark || c.label, color: c.color}); } return out; }
function drawTrend(mx){
  const cv = $("#trend"), W = cv.parentElement.clientWidth, H = 240, d = Math.min(devicePixelRatio || 1, 2.5), g = cv.getContext("2d"), ks = trendKeys(BAND); if (!W) return;
  if (cv.width !== Math.round(W * d)) { cv.width = Math.round(W * d); cv.height = H * d; cv.style.height = H + "px"; } g.setTransform(d, 0, 0, d, 0, 0); g.clearRect(0, 0, W, H);
  const S = TR && TR.series || {}, have = ks.filter(k => (S[k.code] || []).length), x0 = 34, x1 = W - 6, y0 = 8, y1 = H - 20;
  put($("#cards"), ks.map(k => { const s = S[k.code] || []; if (!s.length) return `<div class="card"><i style="background:${k.color}"></i><b>${esc(k.label)}</b><span>–</span></div>`;
    const cur = s.at(-1)[1], med = s.map(p => p[1]).sort((a, b) => a - b)[s.length >> 1], df = cur - med; return `<div class="card"><i style="background:${k.color}"></i><b>${esc(k.label)}</b><span>${lv(BAND, cur).toFixed(1)} ${unit(BAND)}</span><small>${df >= 0 ? "+" : ""}${df.toFixed(1)} vs usual</small></div>`; }).join(""));
  const v = have.flatMap(k => S[k.code].map(p => p[1])); g.font = "11px system-ui"; g.fillStyle = css("--muted");
  if (!v.length) { g.textAlign = "center"; g.fillText(ks.length ? "No data in this window" : "Mark channels above the charts to see their floor", W / 2, H / 2); return; }
  const lo = Math.floor(Math.min(...v) / 5) * 5 - 2, hi = Math.ceil(Math.max(...v) / 5) * 5 + 2, [ta, tb] = [TR.t0, TR.t1], x = t => x0 + (t - ta) / (tb - ta) * (x1 - x0), y = q => y1 - (q - lo) / (hi - lo) * (y1 - y0), o = dbmOff(BAND) || 0, step = hi - lo > 40 ? 10 : 5;
  g.strokeStyle = css("--grid"); g.lineWidth = 1; g.textAlign = "right"; for (let q = Math.ceil((lo + o) / step) * step; q <= hi + o; q += step) { g.beginPath(); g.moveTo(x0, y(q - o)); g.lineTo(x1, y(q - o)); g.stroke(); g.fillText(q, x0 - 5, y(q - o) + 4); }
  g.textAlign = "center"; for (let k = 0; k <= 3; k++) { const t = ta + k * (tb - ta) / 3; g.fillText(SPAN > 90000 ? fmtD(t) : new Date(t * 1000).toLocaleTimeString([], hm), clamp(x(t), x0 + 18, x1 - 18), H - 5); }
  for (const [a, b] of QUIET) if (b > ta && a < tb) { g.fillStyle = css("--accent") + "2e"; g.fillRect(x(Math.max(a, ta)), y0, Math.max(2, x(Math.min(b, tb)) - x(Math.max(a, ta))), y1 - y0); }
  for (const e of EVENTS) if (e.ts > ta && e.ts < tb) { g.strokeStyle = EV_C; g.beginPath(); g.moveTo(x(e.ts), y0); g.lineTo(x(e.ts), y1); g.stroke(); }
  for (const k of have) { const p = S[k.code], dd = p.slice(1).map((q, i) => q[0] - p[i][0]).sort((a, b) => a - b), gap = Math.max((dd[dd.length >> 1] || 0) * 3, (tb - ta) / 50); let pr = null; g.strokeStyle = k.color; g.lineWidth = 1.8; g.lineJoin = "round"; g.beginPath(); for (const q of p) { pr == null || q[0] - pr > gap ? g.moveTo(x(q[0]), y(q[1])) : g.lineTo(x(q[0]), y(q[1])); pr = q[0]; } g.stroke(); }
  const tip = $("#trtip"); tip.hidden = mx == null || mx < x0 || mx > x1; if (tip.hidden) return;
  const t = ta + (mx - x0) / (x1 - x0) * (tb - ta); g.strokeStyle = css("--cross"); g.lineWidth = 1; g.beginPath(); g.moveTo(mx, y0); g.lineTo(mx, y1); g.stroke();
  const ev = EVENTS.find(e => Math.abs(x(e.ts) - mx) < 4); put(tip, `<b>${fmtD(t)}</b>${ev ? `<span>⚑ ${esc(ev.text)}</span>` : ""}` + have.slice(0, 14).map(k => { let b = S[k.code][0]; for (const p of S[k.code]) if (Math.abs(p[0] - t) < Math.abs(b[0] - t)) b = p; return `<span><i style="background:${k.color}"></i>${esc(k.label)} ${lv(BAND, b[1]).toFixed(1)}</span>`; }).join(""));
  tip.style.left = clamp(mx + 10, 0, W - tip.offsetWidth) + "px";
}
$("#trend").addEventListener("pointermove", e => drawTrend(e.offsetX)); $("#trend").addEventListener("pointerleave", () => drawTrend());

// ---------- event tags ----------
const hhmmss = t => { const d = new Date(t * 1000); return [d.getHours(), d.getMinutes(), d.getSeconds()].map(v => String(v).padStart(2, "0")).join(":"); };
function openEvent(ev, cx, cy){
  EVEDIT = {...ev}; $("#evp-title").textContent = ev.id ? "Edit event" : "Tag an event"; $("#evp-time").value = hhmmss(ev.ts);
  $("#evp-date").textContent = new Date(ev.ts * 1000).toLocaleDateString([], {weekday: "short", month: "short", day: "numeric"}); $("#evp-text").value = ev.text || "";
  $("#evp-recent").innerHTML = EVRECENT.map(t => `<option value="${esc(t)}">`).join(""); $("#evp-del").hidden = !ev.id;
  placePop($("#evpop"), cx - 20, cy + 12); setTimeout(() => $("#evp-text").focus(), 0); drawOver();
}
function closeEvent(){ $("#evpop").hidden = true; EVEDIT = null; drawOver(); renderEventList(); }
async function saveEvent(){
  const E = EVEDIT, text = $("#evp-text").value.trim(); if (!E) return; if (!text) return $("#evp-text").focus();
  const d = new Date(E.ts * 1000), [hh, mm, ss] = ($("#evp-time").value || hhmmss(E.ts)).split(":").map(Number); d.setHours(hh, mm, ss || 0, 0);
  try { const s = await postJSON("/api/events", {...(E.id ? {id: E.id} : {source: "web"}), ts: d.getTime() / 1000, text}), i = EVENTS.findIndex(e => e.id === s.id); i >= 0 ? EVENTS[i] = s : EVENTS.push(s); EVENTS.sort((a, b) => a.ts - b.ts); EVRECENT = [text, ...EVRECENT.filter(t => t !== text)]; closeEvent(); }
  catch(e) { $("#evp-title").textContent = "Couldn't save: " + e.message; }
}
$("#evp-save").onclick = saveEvent; $("#evp-cancel").onclick = closeEvent;
$("#evp-del").onclick = async () => { const E = EVEDIT; try { await postJSON("/api/events/delete", {id: E.id}); EVENTS = EVENTS.filter(e => e.id !== E.id); closeEvent(); } catch(e) { $("#evp-title").textContent = "Couldn't delete: " + e.message; } };
$("#evpop").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); saveEvent(); } });
$("#evadd").onclick = e => { const r = e.currentTarget.getBoundingClientRect(); openEvent({ts: isLive() ? nowS() : win()[1]}, r.left, r.bottom); };
function renderEventList(){
  const [a, b] = win(), L = EVENTS.filter(e => e.ts >= a && e.ts <= b).reverse();
  put($("#evlist"), L.length ? L.map(e => `<button class="evrow" data-id="${e.id}"><span class="evt">${fmtD(e.ts)}</span><span class="evx">${esc(e.text)}</span>${e.source && e.source !== "web" ? `<small>${esc(e.source)}</small>` : ""}</button>`).join("")
    : `<div class="none"><b>No events in this window</b><p>Tag what you change, such as “unplugged the baby monitor”, and see what it did to the air. Use Tag event for now, or click the time axis for an earlier moment.</p></div>`);
}
{ const L = $("#evlist"), of = e => { const r = e.target.closest(".evrow"); return r && EVENTS.find(x => x.id === +r.dataset.id); };
  L.addEventListener("click", e => { const ev = of(e); if (ev) openEvent(ev, e.clientX, e.clientY); });
  L.addEventListener("mouseover", e => { const ev = of(e); if (ev) replay(ev.ts); }); L.addEventListener("mouseleave", unreplay); }
async function refreshMarks(){                               // events, quiet periods and the Pi's own link, for the window and a screen around it
  const [a, b] = win(), q = `t0=${(a - SPAN).toFixed(0)}&t1=${(b + SPAN).toFixed(0)}`, secs = Math.min(KEEP_S, Math.ceil(nowS() - a + SPAN));
  const [ev, qu, pl] = await Promise.all([j(`/api/events?${q}`), j(`/api/quiet?seconds=${secs}`), j(`/api/pilink?seconds=${secs}`)].map(p => p.catch(() => null)));
  if (ev && !EVEDIT) { EVENTS = ev.events; EVRECENT = ev.recent; } if (qu) QUIET = qu.periods; if (pl) PILINK = pl;
  drawOver(); if (curTab() === "events") renderEventList();
}

// ---------- I/Q captures ----------
let IQ = null, IQOPEN = new Set(), IQRES = {}, iqTimer = null;
const iqBusy = () => IQ && IQ.request && ["queued", "capturing", "analysing"].includes(IQ.request.state) && nowS() - IQ.request.ts < 600;
async function refreshIQ(){
  try { IQ = await j("/api/iq"); } catch(e) { return; }
  for (const id of IQOPEN) if (!IQRES[id] && IQ.sessions.some(s => s.id === id)) try { IQRES[id] = await j(`/api/iq/result?id=${id}`); } catch(e) {}
  renderIQ(); clearTimeout(iqTimer); if (iqBusy()) iqTimer = setTimeout(refreshIQ, 2500);
}
function renderIQ(){
  const box = $("#iqbox"), B = bandOf(BAND); if (!IQ || !B) return;
  const [fa, fb] = fullWin(BAND), mine = s => (s.lo + s.hi) / 2 >= fa && (s.lo + s.hi) / 2 <= fb, req = IQ.request; let h = "";
  const ss = (IQ.sessions || []).filter(mine).slice(0, 8);
  if (iqBusy() && mine(req)) h += `<div class="iqs iqrun"><b>${fmtRange(req.lo, req.hi)}</b><div class="mutedc">${req.state === "queued" ? "waiting for the receiver…" : req.state === "capturing" ? req.still ? "recording a quarter second…" : req.gapfree ? `recording ${req.seconds} s without gaps…` : `capturing: ${req.got || 0} with activity of ${req.tried || 0} tried (want ${req.n}, up to ${req.seconds} s)` : req.still ? "looking for a picture in it…" : "analysing on the Pi…"}</div></div>`;
  else if (req && req.state === "failed" && mine(req) && nowS() - req.ts < 600) h += `<div class="iqs">Capture failed: ${esc(req.error || "")}</div>`;
  for (const s of ss) { const open = IQOPEN.has(s.id), v = s.verdict;
    h += `<div class="iqs" data-id="${esc(s.id)}"><button class="iqh" aria-expanded="${open}"><b>${fmtRange(s.lo, s.hi)}</b><span class="mutedc">${tstr(s.ts)} · ${s.still ? s.still.found ? "picture found" : "tried for a picture" : `${s.active_captures ?? 0} of ${s.captures ?? 0} with activity`}</span></button>
      <div class="iqv">${s.error ? esc(s.error) : v ? `<b>${esc(v.label)}</b> ${confTag(v.conf)} <span class="mutedc">${esc(v.why)}</span>` : `<span class="mutedc">${s.still ? "no picture" : "nothing above the noise"}</span>`}</div>${open ? (IQRES[s.id] ? iqDetail(IQRES[s.id]) : '<div class="mutedc">loading…</div>') : ""}</div>`; }
  if (!put(box, h ? `<h3>I/Q captures</h3>` + h : "")) return;
  for (const el of box.querySelectorAll(".iqs[data-id]")) { const r = IQRES[el.dataset.id]; if (r && IQOPEN.has(r.id) && !r.error) iqPictures(el, r); }
}
$("#iqbox").addEventListener("click", async e => {
  const again = e.target.closest("[data-rec4]"), r = again && IQRES[again.dataset.rec4]; if (!r) return;
  again.disabled = true;
  try { const q = await postJSON(`/api/iq?lo=${r.lo}&hi=${r.hi}&gapfree=1&bits=4&msps=${r.fs / 1e6}&seconds=${Math.max(.1, r.recording.seconds)}&squelch_db=${r.recording.squelch_db}&by=page`, {}); IQOPEN.add(q.id); refreshIQ(); }
  catch(err) { again.textContent = "Failed: " + err.message; again.disabled = false; }
});
$("#iqbox").addEventListener("click", async e => { const h = e.target.closest(".iqh"); if (!h) return; const id = h.closest(".iqs").dataset.id; if (IQOPEN.has(id)) IQOPEN.delete(id); else { IQOPEN.add(id); renderIQ(); if (!IQRES[id]) try { IQRES[id] = await j(`/api/iq/result?id=${id}`); } catch(err) {} } renderIQ(); });
function iqPictures(el, r){
  const lo = r.fc - r.fs / 2e6, hi = r.fc + r.fs / 2e6, sg = r.img_spectrogram, ci = r.img_captures, dash = (g, f) => { g.strokeStyle = "#fff"; g.setLineDash([4, 3]); for (const q of [r.lo, r.hi]) { g.beginPath(); f(q); g.stroke(); } g.setLineDash([]); };
  if (sg) iqImg(el.querySelector(".iqsg"), sg, {h: 170, axes: (g, L, w, h) => { const Y = f => (hi - f) / (hi - lo) * h; g.textAlign = "right"; for (const f of [hi, r.fc, lo]) g.fillText(f.toFixed(1), L - 3, clamp(Y(f) + 3, 9, h)); dash(g, f => { g.moveTo(L, Y(f)); g.lineTo(L + w, Y(f)); }); g.textAlign = "left"; g.fillText("0 µs", L, h + 12); g.textAlign = "right"; g.fillText(sg.dur_us + " µs", L + w, h + 12); }});
  if (ci) iqImg(el.querySelector(".iqcaps"), ci, {h: clamp(ci.rows * 5, 60, 150), axes: (g, L, w, h) => { const Xq = f => L + (f - lo) / (hi - lo) * w; dash(g, f => { g.moveTo(Xq(f), 0); g.lineTo(Xq(f), h); }); g.textAlign = "left"; g.fillText(lo.toFixed(1), L, h + 12); g.textAlign = "right"; g.fillText(hi.toFixed(1) + " MHz", L + w, h + 12); g.fillText("#1", L - 3, 10); g.fillText("#" + ci.rows, L - 3, h - 2); }});
}
function iqImg(cv, im, opt){
  if (!im || !cv) return;
  const W = cv.clientWidth || 400, H = opt.h; cv.width = Math.round(W * devicePixelRatio); cv.height = Math.round(H * devicePixelRatio); cv.style.height = H + "px";
  const g = cv.getContext("2d"); g.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  const q = Uint8Array.from(atob(im.b64), ch => ch.charCodeAt(0));
  const off = document.createElement("canvas"); off.width = im.cols; off.height = im.rows;
  const og = off.getContext("2d"), id = og.createImageData(im.cols, im.rows);
  for (let i = 0; i < q.length; i++) { const [R, G, B] = ramp(q[i] / 255); id.data[4*i] = R; id.data[4*i+1] = G; id.data[4*i+2] = B; id.data[4*i+3] = 255; }
  og.putImageData(id, 0, 0);
  const L = 46, Bm = 16, w = W - L - 4, h = H - Bm;
  g.fillStyle = css("--grid"); g.fillRect(0, 0, W, H);
  g.imageSmoothingEnabled = false; g.drawImage(off, L, 0, w, h);
  g.fillStyle = css("--muted"); g.font = "10px system-ui";
  opt.axes(g, L, w, h, H);
}
const v0 = r => r.verdict ? `Digital and encrypted video can't be shown. By its shape this looks like: ${esc(r.verdict.label)}` : "Nothing stood out from the noise there: is the camera on?";
function iqDetail(r){
  if (r.error) return `<div class="iqv">${esc(r.error)}</div>`;
  const fmin = r.fc - r.fs / 2e6, fmax = r.fc + r.fs / 2e6;
  const conf = c => `<span class="conf ${c === "decoded" ? "radio" : c}">${c === "decoded" ? "decoded ✓" : c}</span>`;
  const grp = (r.groups || []).map(g => `<tr><td><b>${esc(g.label)}</b> ${conf(g.conf)}<br><span class="mutedc">${esc(g.why)}${g.hopping ? ` · seen at ${g.hopping.length} frequencies: hopping?` : ""}</span></td>
    <td>${g.center_mhz.toFixed(1)} MHz<br>${g.bw_khz >= 1000 ? (g.bw_khz / 1000).toFixed(2) + " MHz" : g.bw_khz + " kHz"} wide</td>
    <td>${g.bursts} burst${g.bursts > 1 ? "s" : ""} in ${g.in_captures} capture${g.in_captures > 1 ? "s" : ""}<br>${g.dur_us[1]} µs typ. (${g.dur_us[0]}–${g.dur_us[2]})</td><td>${g.snr_db} dB SNR</td></tr>`).join("");
  const D = r.decoded || {}, dl = [];
  if (D.wifi) dl.push(`<b>Wi-Fi</b>: ${D.wifi.length} packet header(s): ${[...new Set(D.wifi.map(p => p.format || p.kind + (p.l_rate ? " " + p.l_rate + " Mb/s" : "")))].slice(0, 5).map(esc).join(", ")}`);
  if (D.ieee154) dl.push(`<b>802.15.4</b>: ${D.ieee154.length} frame(s)${[...new Set(D.ieee154.map(p => p.pan || p.mac && p.mac.pan).filter(Boolean))].map(p => " PAN " + esc(p)).join(",")}`);
  if (D.ble) dl.push(`<b>BLE advertising</b>: ${D.ble.length} packet(s) from ${new Set(D.ble.map(p => p.adv_addr || p.addr)).size} address(es)`);
  if (D.dect) dl.push(`<b>DECT</b>: ${D.dect.length} burst(s)`);
  const R = r.recording, each = k => k.every_ms ? `every ${k.every_ms.toFixed(2)} ms (${k.on_time_pct}% on time, ±${k.jitter_us} µs)` : "no fixed rhythm";
  // recordings from before these two were stored: the share comes from the time heard, and when it began isn't known
  const lostN = R ? (1 - R.heard_pct / 100) * R.seconds * r.fs : 0, lostPct = !R ? 0 : 100 - (R.signal_kept_pct ?? (lostN ? 100 * R.kept_samples / (R.kept_samples + lostN) : 100));
  const T = r.still, still = !T ? "" : T.found ? `<a class="still" href="/api/picture?file=${encodeURIComponent(T.file)}" target="_blank" rel="noopener"><img alt="Still picture from the video at ${r.fc} MHz" src="/api/picture?file=${encodeURIComponent(T.file)}"></a>
    <div class="iqv">${esc(T.standard)}, ${T.interlaced ? "interlaced" : "not interlaced"}, from ${T.fields} fields · ${T.snr_db} dB signal to noise${T.moving ? " · the scene was moving, so only a few fields were used" : ""}${T.covered_pct < 99 ? ` · ${T.covered_pct}% of it received, the rest filled in` : ""}</div>`
    : `<div class="iqv"><b>No picture:</b> ${esc(T.why)}. ${v0(r)}</div>`;
  const rec = T ? "" : !R ? "" : `<div class="iqv">${R.seconds} s recorded${R.complete_s < R.seconds ? `, but only the first ${R.complete_s.toFixed(1)} s without gaps: there was more signal than the ESP32 can pass on, and ${lostPct.toFixed(0)}% of it was lost. The table covers the part without gaps` : lostPct > 0 ? `, ${lostPct < 0.1 ? "under 0.1" : lostPct.toFixed(1)}% of the signal lost` : " without gaps"} · ${R.bursts} burst${R.bursts === 1 ? "" : "s"} in the selection${R.bits === 4 ? " · 4-bit samples" : ""}${R.ended ? ` · ended early: ${esc(R.ended)}` : ""}</div>` +
    (R.complete_s < R.seconds && R.bits !== 4 && r.fs <= 8e6 && rxList().some(x => x.gapfree4 && x.ranges.some(q => q[0] <= r.lo && r.hi <= q[1])) ? `<button class="btn sm" data-rec4="${esc(r.id)}" title="Half the bits a sample: a busy signal lasts two to three times as long before the ESP32's memory is full, but each sample is coarser">Record again with 4-bit samples</button>` : "") +
    (R.kinds.length ? `<table><tr><th>Bursts</th><th>Where</th><th>Length</th><th>Repeats</th></tr>${R.kinds.slice(0, 8).map(k => `<tr><td>${k.count}</td><td>${k.center_mhz.toFixed(2)} MHz<br>${k.level_db} dB over noise</td><td>${k.dur_us} µs</td><td>${each(k)}</td></tr>`).join("")}</table>` : "");
  const plain = T && (T.found || !r.img_spectrogram);         // a picture says it all, and so does silence
  return `${still}${rec}${plain ? "" : `<canvas class="iqsg"></canvas><div class="mutedc">Spectrogram of the busiest capture (${r.img_spectrogram ? r.img_spectrogram.dur_us : "?"} µs) · dashed = your selection</div>
    <canvas class="iqcaps"></canvas><div class="mutedc">Each row = one capture (average spectrum), newest at the bottom</div>
    ${grp ? `<table><tr><th>What</th><th>Where</th><th>Bursts</th><th>Level</th></tr>${grp}</table>` : `<div class="iqv mutedc">No bursts above the noise in the selection.</div>`}
    ${dl.length ? `<div class="iqv">Decoded: ${dl.join(" · ")}</div>` : `<div class="mutedc">No packets decoded (the decoders cover Wi-Fi, BLE advertising, 802.15.4 and DECT).</div>`}`}
    <div class="mutedc">LO ${r.fc} MHz · ${r.fs / 1e6} MS/s · ${R ? `${r.captures} stretches of signal, ${R.looked_at} analysed` : `${r.active_captures} active of ${r.meta && r.meta.tried || r.captures} captures, ${r.cap_us} µs each`} · gain ${r.meta ? r.meta.gain : "?"} · analysed in ${r.analyse_s} s</div>
    <div class="iqdl">Samples (SigMF, int8 I/Q, opens in inspectrum / URH / GNU Radio / SDR++): <a href="/api/iq/file?id=${r.id}&ext=sigmf-meta" download>.sigmf-meta</a><a href="/api/iq/file?id=${r.id}&ext=sigmf-data" download>.sigmf-data</a></div>`;
}