// Decoded data: what signals said, whatever decoder read them (decoded.py). One kind of card for all of it, on the Decoded
// page for every band and in the side panel for the band on show. A kind can add its own view above its cards:
// or lay its cards out its own way: DEC_LIST.nearby = items => html
//   DEC_VIEW.aircraft = (el, items) => { ... };  DEC_VIEW.aircraft.trail = true;   // trail: ask for where each has been
const DEC_VIEW = {}, DEC_LIST = {}, DOPEN = new Set(), DHIST = {};
const DEC_STALE_S = 600;                                     // a song or a reading older than this isn't "now"
const DEC_NEED = {                                           // what a kind is read from, for when there's nothing of it
  aircraft: {bands: ["adsb"], from: "Aircraft report who and where they are on 1090 MHz."},
  station: {bands: ["fm", "am"], from: "Stations send their name and what's playing along with the sound."},
  sensor: {bands: ["ism433", "ism915", "ism315", "sec345", "ism868"], from: "Weather stations, doorbells and utility meters talk every minute or so."},
  car: {bands: ["ism315"], from: "Tire pressure sensors send now and then while a car is driving. Sensors that go together are put together as one car."},
  nearby: {bands: [], from: "Bluetooth devices advertise themselves about every second; Zigbee and Thread devices talk now and then."},
  lightning: {bands: [], from: "A strike is heard as a click across many frequencies at once."},
};
let DEC = null, DQ = {k: store.get("deckind", ""), q: ""}, DSPAN = +store.get("decspan", 3600) || 3600;
const decKey = e => e.kind + "|" + (e.model || "") + "|" + e.id;
const decVal = v => typeof v === "number" ? String(+v.toFixed(3)) : String(v);
function decCard(e){
  const k = decKey(e), open = DOPEN.has(k), now = nowS(), old = e.line_ts && now - e.line_ts > DEC_STALE_S, H = DHIST[k];
  const F = Object.entries(e.fields || {}), what = e.kind === "station" ? "Earlier" : e.kind === "car" ? "When it was heard" : e.lat != null ? "Seen" : "Said before";
  return `<div class="dcard ${e.kind}${open ? " open" : ""}${now - e.last > DEC_STALE_S ? " old" : ""}" data-k="${esc(k)}">
    <button class="dhead" aria-expanded="${open}"><b>${esc(e.title)}${e.confidence !== "decoded" ? ` ${confTag(e.confidence)}` : ""}</b><span class="dago">${agoT(e.last)}</span>
      <span class="dline">${e.line ? (old && e.kind === "station" ? `<i>earlier</i> ` : "") + esc(e.line) : `<span class="mutedc">no details yet</span>`}</span>
      <span class="dmeta">${fmtMHz(e.freq)}${/^\d/.test(bandOf(e.band)?.short || "") ? "" : " · " + esc(bandOf(e.band)?.short || e.band)} · ${e.data && e.data.heard ? `${esc(e.source)} · ` : ""}${e.kind === "car" ? `heard ${e.data.week}× in 7 days, ${e.data.visits}× in all` : `${e.n.toLocaleString()} ${e.kind === "lightning" ? "strike" : "message"}${e.n === 1 ? "" : "s"}`}</span></button>
    ${open ? `<div class="dmore">${F.length ? `<dl>${F.map(([a, v]) => `<dt>${esc(a)}</dt><dd>${esc(decVal(v))}${now - e.at[a] > DEC_STALE_S && now - e.last < DEC_STALE_S ? ` <small>${agoT(e.at[a])}</small>` : ""}</dd>`).join("")}</dl>` : ""}
      ${H && H.length > (e.kind === "car" ? 0 : 1) ? `<h3>${what}</h3><ol class="dhist">${H.slice(0, e.kind === "car" ? 100 : 12).map(h => `<li><time>${e.kind === "car" ? new Date(h.ts * 1000).toLocaleString([], {weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit"}) : fmtD(h.ts)}</time>${esc(h.line)}</li>`).join("")}</ol>` : ""}
      <div class="dact">${e.kind === "station" ? `<button class="playb" data-play="${e.freq}" data-mode="auto">▶ Listen</button>` : ""}${e.kind === "car" ? `<button class="playb" data-carname="${esc(e.id)}">Name this car</button><button class="playb" data-carforget="${esc(e.id)}">Delete its log</button>` : ""}<button class="playb" data-dgo="${esc(e.band)}" data-f="${e.freq}">Show on the waterfall</button></div>
      <p class="sub">${e.data && e.data.heard ? "" : `Read by ${esc(e.source)}${e.rssi != null ? `, best ${(+e.rssi).toFixed(1)} dB` : ""}. `}First ${tstr(e.first)}.</p></div>` : ""}</div>`;
}
// what's there now first, then in an order that stays put from one refresh to the next
const decSort = L => [...L].sort((a, b) => (nowS() - b.last < DEC_STALE_S) - (nowS() - a.last < DEC_STALE_S) || (nowS() - a.last >= DEC_STALE_S ? b.last - a.last : 0) || (a.kind === "station" ? a.freq - b.freq : a.title.localeCompare(b.title)));
const decCards = L => `<div class="dgrid">${decSort(L).map(decCard).join("")}</div>`;
async function decHist(e){
  try { DHIST[decKey(e)] = (await j(`/api/decoded/history?kind=${e.kind}&id=${encodeURIComponent(e.id)}${e.model ? "&model=" + encodeURIComponent(e.model) : ""}&seconds=86400`)).rows; } catch(err) {}
}
function decClick(items, redraw){
  return async ev => {
    const go = ev.target.closest("[data-dgo]"); if (go) return decGoto(go.dataset.dgo, +go.dataset.f);
    const h = ev.target.closest(".dhead"); if (!h) return;
    const k = h.parentElement.dataset.k, e = items().find(x => decKey(x) === k); if (!e) return;
    if (DOPEN.delete(k)) return redraw(); DOPEN.add(k); redraw(); await decHist(e); redraw();
  };
}
function decGoto(band, f){                                   // the band's charts, with the signal's frequency marked
  if (!bandOf(band)) return; if (ZOOM[band] && (f < ZOOM[band][0] || f > ZOOM[band][1])) delete ZOOM[band];
  setBand(band, true); setView("charts"); const B = bandOf(band), w = Math.max(B.step * 3, (B.f_hi - B.f_lo) / 400);
  HILITE = {band, lo: f - w, hi: f + w, color: tone(B.color || FALLBACK)}; drawOver();
}

// ---------- the page ----------
async function loadDecoded(){
  const s = DSPAN, tr = Object.values(DEC_VIEW).some(v => v.trail) ? "&trail=1" : "";
  try { const r = await j(`/api/decoded?seconds=${s}${tr}`); if (s !== DSPAN) return; DEC = r; renderDecoded(); }
  catch(e) { put($("#d-body"), `<div class="none"><b>Couldn't load</b><p>${esc(e.message)}</p></div>`); }
  for (const e of DEC ? DEC.items : []) if (DOPEN.has(decKey(e)) && VIEW === "dec") await decHist(e);
  try { renderUnknown(await j("/api/unknowns")); } catch(e) {}
}
const refreshDecoded = loadDecoded;                          // for a view that wants fresher data than the page asks for
function decNone(k){                                         // nothing of this kind: say why, and what would change that
  const N = DEC_NEED[k.id], on = (N ? N.bands : []).filter(assignOf), can = (N ? N.bands : []).filter(b => bandOf(b));
  if (!N) return "";
  return `<div class="dnone"><p>${N.from} ${on.length || !can.length ? `Nothing in the last ${spanName(DSPAN)}.` : `No receiver is listening there now.`}</p>${!on.length && can.length ? `<button class="btn sm" data-dbands>Choose bands to scan</button>` : on.length ? `<button class="btn sm" data-dgo="${on[0]}" data-f="${(bandOf(on[0]).f_lo + bandOf(on[0]).f_hi) / 2}">Look at ${esc(bandOf(on[0]).short)}</button>` : ""}</div>`;
}
function renderDecoded(){
  if (!DEC) return; const q = DQ.q.trim().toLowerCase();
  const hit = e => !q || [e.title, e.line, e.id, e.freq, e.band, bandOf(e.band)?.label, ...Object.values(e.fields || {})].join(" ").toLowerCase().includes(q);
  const K = DEC.kinds.filter(k => DEC_NEED[k.id] || k.n);
  if (DQ.k && !K.some(k => k.id === DQ.k)) DQ.k = "";
  put($("#d-kind"), `<button data-k="" aria-pressed="${!DQ.k}">All</button>` + K.map(k => `<button data-k="${k.id}" aria-pressed="${DQ.k === k.id}">${esc(k.label)}${k.n ? ` <em>${k.n}</em>` : ""}</button>`).join(""));
  $$("#d-span button").forEach(b => b.setAttribute("aria-pressed", +b.dataset.s === DSPAN));
  const show = K.filter(k => !DQ.k || k.id === DQ.k), body = $("#d-body"), sig = show.map(k => k.id).join();
  if (body.dataset.sig !== sig) { body.dataset.sig = sig; body._html = null; body.innerHTML = show.map(k => `<section data-k="${k.id}"><h2>${esc(k.label)} <small></small></h2><div class="dview" hidden></div><div class="dlist"></div></section>`).join(""); }
  for (const k of show) {
    const S = body.querySelector(`section[data-k="${k.id}"]`), all = DEC.items.filter(e => e.kind === k.id), L = all.filter(hit); S.hidden = !!q && !(k.id === "car" ? carList(L) : L).length;
    if (k.id === "station" && assignOf("fm") && !S.querySelector("h2 button")) S.querySelector("h2").insertAdjacentHTML("beforeend", ` <button class="playb" data-dread title="Go over the whole FM band now: about 3 minutes, sweeps on that receiver pause">Read all stations now</button>`);
    if (k.id === "sensor") decLive(S, DLIVE_BANDS); if (k.id === "car") decLive(S, ["ism315"]);
    S.querySelector("small").textContent = k.n ? `${k.n} ${k.n === 1 ? k.one : k.many}` : "";
    put(S.querySelector(".dlist"), L.length || k.id === "car" && CARS_ALL ? (DEC_LIST[k.id] || decCards)(L) : decNone(k));
    const V = DEC_VIEW[k.id], el = S.querySelector(".dview"); if (V) { el.hidden = !all.length; try { V(el, all); } catch(e) { console.error(e); } }
  }
}
const UNK_T = {waiting: "waiting for it to show again", capturing: "capturing it now", needs_ai: "captured, no decoder knows it"};
function renderUnknown(r){
  const L = r.signals.filter(u => UNK_T[u.state]).sort((a, b) => b.last - a.last); $("#d-unk").hidden = !L.length;
  $("#d-unk-n").textContent = `${L.length} signal${L.length === 1 ? "" : "s"} the scanner is still working out`;
  put($("#d-unk-list"), `<table class="tbl">${L.slice(0, 60).map(u => `<tr><td><b>${fmtMHz(+u.center.toFixed(3))}</b><br><span class="mutedc">${esc(bandOf(u.band)?.short || u.band)}</span></td><td>${esc(u.label)}<br><span class="mutedc">${UNK_T[u.state]}${u.summary ? ": " + esc(u.summary) : ""}</span></td><td class="nw">${agoT(u.last)}</td><td><button class="playb" data-dgo="${esc(u.band)}" data-f="${u.center}">Show</button></td></tr>`).join("")}</table>`);
}
// Listen live: the receiver stays on one sensor band while this page asks for it, so a doorbell or remote isn't missed
const DLIVE = {ses: null, timer: null, err: ""}, DLIVE_BANDS = ["ism433", "ism315", "sec345", "ism868"];
function decLive(S, bands){
  const h = S.querySelector("h2"); let el = h.querySelector(".dlive"); if (!el) { h.insertAdjacentHTML("beforeend", `<span class="dlive"></span>`); el = h.querySelector(".dlive"); }
  const on = DLIVE.ses && DLIVE.ses.band;
  put(el, bands.filter(b => bandOf(b) && (assignOf(b) || b === on)).map(b => `<button class="playb" data-dlive="${b}" aria-pressed="${b === on}" title="${b === on ? "Go back to sweeping the other bands" : "The receiver stays on this band while this page is open, so nothing is missed; its other bands wait"}">${b === on ? "Stop listening" : "Listen live"}: ${esc(bandOf(b).short)} MHz</button>`).join("")
    + (DLIVE.err ? ` <span class="bdlg-msg bad" role="status">${esc(DLIVE.err)}</span>` : on ? ` <span class="mutedc" role="status">${bands.length > 1 ? "press your remote or doorbell now; it shows within about 10 s" : "a car shows within about 10 s of its tires being heard"}</span>` : ""));
}
function decLiveSet(r){                                      // what the scanner says is running
  const q = r && r.active && r.request && r.request.mode === "sensors" ? r.request : null; DLIVE.ses = q;
  clearInterval(DLIVE.timer); DLIVE.timer = q ? setInterval(decLiveKeep, 5000) : null;
}
async function decLiveKeep(){
  if (document.hidden || VIEW !== "dec" || !DLIVE.ses) return;                                 // not looking any more: it runs out by itself
  try { const r = await postJSON("/api/audio/keep", {id: DLIVE.ses.id}); if (!r.active || !r.request || r.request.id !== DLIVE.ses.id) decLiveSet(null); } catch(e) { return; }
  loadDecoded();
}
async function decLiveToggle(band){
  DLIVE.err = ""; const was = DLIVE.ses;
  try {
    if (was) await postJSON("/api/audio/stop", {id: was.id});
    decLiveSet(was && was.band === band ? null : {active: true, request: await postJSON("/api/audio/start", {mode: "sensors", band})});
  } catch(e) { DLIVE.err = "Couldn't start: " + e.message; decLiveSet(null); }
  renderDecoded();
}
async function readStations(b){
  b.disabled = true;
  try { const r = await postJSON("/api/listen/now", {band: "fm"}); b.textContent = `Reading, about ${Math.max(1, Math.round(r.seconds / 60))} min…`; setTimeout(() => { b.disabled = false; b.textContent = "Read all stations now"; }, r.seconds * 1000); }
  catch(err) { b.disabled = false; b.textContent = "Couldn't start: " + err.message; }
}
VIEW_OPEN.dec = async () => { try { decLiveSet(await j("/api/audio")); } catch(e) {} loadDecoded(); };
$("#d-kind").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; DQ.k = b.dataset.k; store.set("deckind", DQ.k); renderDecoded(); });
$("#d-span").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; DSPAN = +b.dataset.s; store.set("decspan", DSPAN); renderDecoded(); loadDecoded(); });
$("#d-q").addEventListener("input", e => { DQ.q = e.target.value; renderDecoded(); });
$("#d-body").addEventListener("click", decClick(() => (DEC ? DEC.items : []).concat(CARS_ALL && CARS ? CARS.items : []), renderDecoded));
$("#d-body").addEventListener("click", e => {
  if (e.target.closest("[data-dbands]")) return openBands();
  const b = e.target.closest("[data-dread]"); if (b) readStations(b);
  const l = e.target.closest("[data-dlive]"); if (l) decLiveToggle(l.dataset.dlive);
});
$("#d-unk-list").addEventListener("click", e => { const g = e.target.closest("[data-dgo]"); if (g) decGoto(g.dataset.dgo, +g.dataset.f); });
every(() => { if (VIEW === "dec") loadDecoded(); }, 10000);

// ---------- the band on show ----------
let DBAND = {band: null, items: []}, STRIKES = [];
async function loadBandDecoded(){
  const b = BAND, r = await j(`/api/decoded?band=${b}&${winQ()}`); if (b === BAND) DBAND = {band: b, items: r.items};
}
async function refreshStrikes(){                             // marked on the waterfall of every band low enough to hear lightning
  const B = bandOf(BAND); if (!B || B.f_lo > 300) return;
  const r = await j(`/api/decoded?kind=lightning&${winQ()}`), was = STRIKES.length; STRIKES = r.strikes; if (was || STRIKES.length) drawOver();
}
$("#decoded").addEventListener("click", decClick(() => DBAND.items, () => renderDecodedTab()));
