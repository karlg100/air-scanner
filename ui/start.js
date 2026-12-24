// Puts the page together: the band on show, the channel chips, keyboard shortcuts and what is refreshed how often.

// ---------- the band on show ----------
function renderBandBtn(){
  const B = bandOf(BAND); if (!B) return; $("#bandbtn").style.setProperty("--cc", bandColor(BAND));
  $("#bb-short").textContent = B.short; $("#bb-range").textContent = fmtRange(B.f_lo, B.f_hi); document.title = `${B.short} · Air Scanner`;
  const L = scanned(); $("#band-prev").disabled = $("#band-next").disabled = !L.some(b => b !== BAND);
}
function setBand(id, fromHash){
  if (!bandOf(id)) return; if (id !== BAND || !T) { hideSel(); AIRF = PIN = HILITE = null; hidePop(); clearTimeout(hovTimer); hovBin = HOVSPEC = HOV = null; VSPEC = null; }
  BAND = id; if (id !== "focus") store.set("band", id);
  if (!fromHash && VIEW === "charts") { const h = "#band-" + id; if (location.hash !== h) history.pushState(null, "", h); }
  renderBandBtn(); renderChips(); zoomChip(); antButton(); layout(); showEmpty(); readout(); ensure(); latest(); refreshBoxes(); refreshTags(); refreshStrikes().catch(() => {}); showTab(TAB); renderAir();
}
function stepBand(d){                                        // the next scanned band up or down, wrapping at the ends
  const L = scanned(); if (!L.length) return; let i = L.indexOf(BAND);
  if (i < 0) { const f = bandOf(BAND) ? bandOf(BAND).f_lo : 0, k = L.findIndex(b => bandOf(b).f_lo > f); i = d > 0 ? (k < 0 ? 0 : k) : ((k < 0 ? L.length : k) - 1 + L.length) % L.length; } else i = (i + d + L.length) % L.length;
  setBand(L[i]);
}
$("#band-prev").onclick = () => stepBand(-1); $("#band-next").onclick = () => stepBand(1);

// ---------- channel chips ----------
const WNAME = {"20": "20 MHz", "40+": "40+ MHz", "40-": "40− MHz"};
function renderChips(){
  const cs = channelsOf(BAND), pre = (p, t, title) => `<button class="link" data-p="${p}" title="${title || ""}">${t}</button>`; let h = "";
  if (BAND === "wifi") h += `<button class="chip w" id="widthbtn" title="Channel width marked on the charts. 40+ and 40− pair a channel with the one 4 above or below">${WNAME[WIDTH]}</button>`;
  if (BAND === "wifi5") h += `<button class="chip w" id="widthbtn" title="Channel width marked on the charts">${W5} MHz</button>`;
  let group = null;
  h += cs.map(c => { let g = ""; if (BAND === "wifi5") { const u = UNII5.find(([, a, b]) => +c.label >= a && +c.label <= b)[0].replace("UNII-", "U"); if (u !== group) { group = u; g = `<span class="cl">${u}</span>`; } }
    return g + `<button class="chip${c.dfs ? " dfs" : ""}" data-ch="${esc(c.k)}" aria-pressed="${ENABLED.has(c.k)}" style="--cc:${c.color};--ci:${inkOn(c.color)}" title="${esc(c.title)}${c.user ? ". Right-click to remove" : ""}">${esc(c.label)}</button>`; }).join("");
  if (BAND === "wifi") h += pre("US", "US", "Channels 1, 6, 11") + pre("EU", "EU", "Channels 1, 5, 9, 13") + pre("All", "All") + pre("None", "None");
  if (BAND === "wifi5") h += pre("busy", "Busy", "Channels the scanner found in use") + pre("aps", "Mine", "The channels your access points use") + pre("clear", "None");
  if (BAND === "n41") h += pre("add", "Add carrier", "From your phone's channel number or a frequency");
  if (cs.length > 1 && !["wifi", "wifi5"].includes(BAND) && cs.some(c => ENABLED.has(c.k))) h += pre("clear", "None");
  put($("#chans"), h);
}
const chipsChanged = () => { saveCh(); renderChips(); draw(); if (curTab() === "floor") refreshTab(); };
$("#chans").addEventListener("click", e => {
  const b = e.target.closest("button"); if (!b) return;
  if (b.id === "widthbtn") { if (BAND === "wifi5") { W5 = {"20": "40", "40": "80", "80": "160", "160": "20"}[W5]; store.set("w5", W5); } else { WIDTH = {"20": "40+", "40+": "40-", "40-": "20"}[WIDTH]; store.set("width", WIDTH); } renderChips(); return draw(); }
  if (b.dataset.ch) { const k = /^\d+$/.test(b.dataset.ch) ? +b.dataset.ch : b.dataset.ch; ENABLED.has(k) ? ENABLED.delete(k) : ENABLED.add(k); return chipsChanged(); }
  const p = b.dataset.p, all = channelsOf(BAND).map(c => c.k);
  if (p === "add") return openN41(b);
  if (PRESETS[p]) { ALL_CH.forEach(c => ENABLED.delete(c)); PRESETS[p].forEach(c => ENABLED.add(c)); }
  if (p === "clear" || p === "busy") all.forEach(k => ENABLED.delete(k));
  if (p === "busy") ((CLS.wifi5 || {}).detections || []).filter(d => d.kind === "wifi" && d.channel).forEach(d => ENABLED.add("w" + d.channel));
  if (p === "aps") { store.set("ch5init", ""); j(`/api/modem?${winQ()}`).then(m => { MODEM = m; initCh5(); chipsChanged(); }).catch(() => {}); return; }
  chipsChanged();
});
$("#chans").addEventListener("contextmenu", e => { const b = e.target.closest("button"), id = b && (b.dataset.ch || "").slice(2); if (!N41C.some(c => c.id === id)) return; e.preventDefault(); N41C = N41C.filter(c => c.id !== id); ENABLED.delete("c:" + id); saveN41(); chipsChanged(); });
$("#chans").addEventListener("wheel", e => { const c = $("#chans"); if (c.scrollWidth > c.clientWidth && Math.abs(e.deltaY) > Math.abs(e.deltaX)) { c.scrollLeft += e.deltaY; e.preventDefault(); } }, {passive: false});
function parseCarrier(txt){                                  // NR-ARFCN, LTE EARFCN or MHz, as the centre of a carrier in band 41
  const v = parseFloat(String(txt).replace(/[^0-9.]/g, "")); if (!isFinite(v)) return null;
  if (v >= 499200 && v <= 537999) return {f: v * 0.005, how: `NR-ARFCN ${v} is ${(v * 0.005).toFixed(2)} MHz`};
  if (v >= 39650 && v <= 41589) return {f: 2496 + 0.1 * (v - 39650), how: `LTE EARFCN ${v} is ${(2496 + 0.1 * (v - 39650)).toFixed(1)} MHz`};
  return v >= 2496 && v <= 2690 ? {f: v, how: `${v} MHz`} : null;
}
const N41_HINT = $("#n41-hint").textContent;
function openN41(b){ const r = b.getBoundingClientRect(); $("#n41-in").value = $("#n41-name").value = ""; $("#n41-hint").textContent = N41_HINT; placePop($("#n41pop"), r.left - 120, r.bottom + 8); $("#n41-in").focus(); }
$("#n41-in").addEventListener("input", () => { const c = parseCarrier($("#n41-in").value); $("#n41-hint").textContent = c ? `${c.how}, the centre of a ${$("#n41-w").value} MHz carrier` : N41_HINT; });
$("#n41-cancel").onclick = closePops;
$("#n41-add").onclick = () => {
  const c = parseCarrier($("#n41-in").value), w = +$("#n41-w").value; if (!c) return $("#n41-in").focus(); const id = "u" + Date.now().toString(36);
  N41C.push({id, lo: Math.max(2496, c.f - w / 2), hi: Math.min(2690, c.f + w / 2), label: $("#n41-name").value.trim() || `${w} MHz @${c.f.toFixed(1)}`}); ENABLED.add("c:" + id); saveN41(); closePops(); chipsChanged();
};
$("#n41pop").addEventListener("keydown", e => { if (e.key === "Enter") $("#n41-add").click(); });

// ---------- live data ----------
async function latest(){
  const b = BAND; if (!b || !isLive()) return;
  try { const L = await j("/api/latest?band=" + b); LATEST[b] = parseSpec(L, bandOf(b)); if (b === BAND) { showEmpty(); if (!HOVSPEC) draw(); } } catch(e) {}
}
let wasFocus = false, liveBusy = false;
async function refreshLive(){
  if (liveBusy) return; liveBusy = true;
  try {
    META = await j("/api/meta"); if (META.now) SKEW = META.now - Date.now() / 1000;
    renderSdr(); renderFocus(); renderBandBtn();
    const f = focusOn(); if (f && !wasFocus) { const back = BAND; delete ZOOM.focus; for (const k of TEX.keys()) if (k.startsWith("focus|")) TEX.delete(k); if (T && T.band === "focus") T = null; LATEST.focus = null; setBand("focus", true); if (back !== "focus") store.set("band", back); } else if (!f && BAND === "focus") setBand(startBand(), true); wasFocus = f;
    if (!bandOf(BAND)) setBand(startBand(), true);
    const age = nowS() - (META.last_ts || 0);
    put($("#status"), `<i class="stdot ${age < 15 ? "ok" : age < 120 ? "warn" : "bad"}"></i> ${META.last_ts ? `last sweep ${agoT(META.last_ts)}` : "no sweeps yet"} · ${(META.sweeps || 0).toLocaleString()} sweeps stored`);
    showEmpty(); if (!HOV) readout(); await latest();
  } catch(e) { put($("#status"), `<i class="stdot bad"></i> ${QUIET_END > nowS() ? "The Pi's radio is off; reconnecting when it is back" : esc(e.message)}`); document.body.classList.toggle("offline", !META); }
  liveBusy = false;
}
const startBand = () => { const b = store.get("band", ""), L = scanned().filter(x => x !== "focus"); return bandOf(b) ? b : L.includes("wifi") ? "wifi" : L[0] || Object.keys(META.bands)[0]; };
let tick = 0;
every(() => {                                                // the picture moves with time; new rows come less often the more time a row covers
  tick++; if (!META || VIEW !== "charts" && VIEW !== "signals") return; showQuiet(); if (!isLive()) return;
  if (!DRAG && tick % clamp(Math.round(binS() / 2), 1, 30) === 0) draw();
  if (tick % clamp(Math.round(binS() * 1.5), 4, 60) === 0) ensure(true);
}, 1000);
every(refreshLive, 4000); every(refreshTags, 15000); every(() => { if (isLive() && (VIEW === "charts" || VIEW === "signals")) refreshBoxes(); }, 20000);
every(refreshMarks, 30000); every(() => refreshStrikes().catch(() => {}), 30000); every(() => { if (isLive() && curTab() !== "signals") refreshTab(); }, 20000); every(refreshHw, 15000); every(() => { loadCat().catch(() => {}); }, 120000);
VIEW_SUBS.push(refreshBoxes, refreshMarks, () => refreshStrikes().catch(() => {}), () => { if (curTab() !== "signals") refreshTab(); });
VIEW_OPEN.charts = VIEW_OPEN.signals = () => { requestAnimationFrame(() => { layout(); ensure(); refreshTab(); }); };

// ---------- pop-ups close when you click elsewhere ----------
function closePops(){ $("#lpop").hidden = $("#n41pop").hidden = true; $("#listenbtn").setAttribute("aria-expanded", "false"); if (!$("#evpop").hidden) closeEvent(); }
document.addEventListener("pointerdown", e => { if (!e.target.closest(".pop") && !e.target.closest("#listenbtn") && $$(".pop").some(p => !p.hidden)) closePops(); });

// ---------- keyboard ----------
document.addEventListener("keydown", e => {
  if (e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.key === "Escape") { if (anyDialog()) return; if ($$(".pop").some(p => !p.hidden)) return closePops(); if (SEL) return hideSel(); if (PIN) return unpin(); if (AIRF) { AIRF = null; renderAir(); return drawOver(); } if (VIEW !== "charts") return setView("charts"); if (zoomed()) $("#zoomchip").click(); return; }
  if (anyDialog() || e.target.closest("input,select,textarea")) return;
  const k = e.key; if (k === "b" || k === "B") { e.preventDefault(); return openBands(); }
  if (VIEW !== "charts" && VIEW !== "signals") return;
  const act = {"[": () => stepBand(-1), "]": () => stepBand(1), s: () => $("#sidebtn").click(), ArrowDown: () => shuttleBy(-.25), ArrowUp: () => shuttleBy(.25), PageDown: () => shuttleBy(-1), PageUp: () => shuttleBy(1), Home: () => setEnd(nowS() - KEEP_S + SPAN), End: () => glide(nowS()),
    ArrowLeft: () => { if (zoomed()) { const [a, b] = fWin(), d = (b - a) / 5; setZoom(a - d, b - d); } }, ArrowRight: () => { if (zoomed()) { const [a, b] = fWin(), d = (b - a) / 5; setZoom(a + d, b + d); } }}[k];
  if (act && !(e.target.closest(".side") && /^(Arrow|Page|Home|End)/.test(k))) { e.preventDefault(); act(); }
});
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { CSSV = {}; draw(); if (curTab() === "floor") drawTrend(); });
matchMedia(PAGED).addEventListener("change", e => { if (!e.matches && VIEW === "signals") setView("charts"); });

// ---------- go ----------
document.body.classList.toggle("noside", store.get("side", "1") === "0"); $("#sidebtn").setAttribute("aria-pressed", store.get("side", "1") !== "0");
(async () => {
  updateShuttle(); await refreshLive(); if (!META) return void setTimeout(() => location.reload(), 5000);
  const v = Object.keys(VIEW_HASH).find(k => VIEW_HASH[k] === location.hash); if (!/^#(band|full)-/.test(location.hash) && !v && BAND && !focusOn()) history.replaceState(null, "", "#band-" + BAND);
  fromHash(); setBand(BAND, true); loadCat().then(renderAir).catch(() => {}); refreshMarks(); refreshHw();
})();
