// The other pages: recordings and the pictures they make, everything heard that carries sound or pictures, and the
// police, fire and EMS channels nearby.

// ---------- pictures: weather fax, SSTV, satellites ----------
let PICS = [], PICSRC = [];
const PICKIND = {wefax: "Weather fax", sstv: "SSTV", satellite: "Satellite", video: "Video still"};
// what a picture decoder is doing with the sound right now
function decSays(L){
  if (!L || !L.length) return "starting…";
  const on = L.find(x => x.image); if (on) return `receiving a picture${on.mode ? ` (${on.mode})` : ""}, ${on.lines} lines so far`;
  if (L.some(x => x.state === "start" || x.state === "phasing")) return "fax start tone heard, the chart comes next";
  const what = L.length > 1 ? "a fax or SSTV picture" : L[0].decoder === "sstv" ? "an SSTV picture" : "a fax";
  return L.some(x => x.tones) ? `picture-like tones heard, looking for ${what}` : `only noise or speech so far, waiting for ${what}`;
}
async function refreshPictures(){
  let p, a;
  try { [p, a] = await Promise.all([j("/api/pictures"), j("/api/audio")]); } catch(e) { return; }
  PICS = p.pictures; renderSources(p.sources || []); renderTries(p.tries || []);
  const live = a.active && a.request && (a.request.decoder || a.request.mode === "iq") ? a : null;
  const st = (live && live.state) || {};
  $("#picnow").innerHTML = live ? `<span class="pdot"></span><b>${esc(live.request.label || (live.request.mhz + " MHz"))}</b>
    ${live.request.mode === "iq" ? `recording raw I/Q at ${live.request.mhz} MHz · ${st.seconds != null ? fmtS(st.seconds) + ", " + st.mb + " MB" : "starting…"}`
      : `listening for ${esc({wefax: "weather fax", sstv: "SSTV", auto: "fax or SSTV"}[live.request.decoder] || "pictures")} at ${live.request.mhz} MHz ${esc(live.request.mode)} · ${esc(decSays(st.pictures))}`}
    · until ${new Date(live.request.until * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}` : "";
  const bust = Math.floor(Date.now() / 5000);
  $("#picgrid").innerHTML = PICS.slice(0, 60).map(m => `<div class="pic${m.state === "receiving" ? " live" : ""}">
      <a class="im" href="/api/picture?file=${encodeURIComponent(m.file)}" target="_blank" rel="noopener">${m.ready ? `<img loading="lazy" alt="${esc(PICKIND[m.kind] || m.kind)} ${esc(tstr(m.started))}" src="/api/picture?file=${encodeURIComponent(m.file)}${m.state === "receiving" ? "&t=" + bust : ""}">` : ""}</a>
      <div class="pm"><b title="${esc(m.mode || "")}">${esc(PICKIND[m.kind] || m.kind)}${m.mode ? " · " + esc(m.mode) : ""}</b>
        <div class="row"><span>${esc(tstr(m.started))} · ${m.mhz != null ? (+m.mhz).toFixed(m.mhz < 30 ? 4 : 3) + " MHz" : ""}</span></div>
        <div class="row"><span>${m.state === "receiving" ? `receiving · ${m.lines} lines` : m.lines ? m.lines + " lines" : ""}${m.state === "partial" ? " · cut short" : ""}</span><button data-picdel="${esc(m.id)}" title="Delete this picture">Delete</button></div></div></div>`).join("") || `<div class="picnone"><b>No pictures yet.</b> They appear here as soon as one is received, whatever kind it is.</div>`;
}
// what each kind of picture takes, and the way to try for one
function renderSources(S){
  PICSRC = S;
  const T = {ready: ["on", "can be tried"], weak: ["warn", "unlikely with this antenna"], no: ["no", "not possible yet"]};
  const act = s => {
    if (s.state === "no") return "";
    if (s.kind === "video") return `<button class="btn" data-go="wifi5">Open the 5 GHz chart</button>`;
    if (s.kind === "wefax") return `<button class="btn" data-fax>Record ${esc(s.next.name)} at ${new Date(s.next.at * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"})}</button>`;
    if (s.kind === "sstv") return `<button class="btn" data-play="${s.mhz}" data-mode="${s.mode}" data-dec="sstv">Listen at ${fmtMHz(s.mhz)}</button>`;
    return ""; };
  const how = s => s.kind === "video" ? "Click a wide signal there, or drag across it, and choose Try for a picture." : s.kind === "wefax" ? "Sweeps on that receiver pause for 20 minutes. The US weather service may be ending these broadcasts." : "";
  put($("#pic-src"), S.map(s => `<div class="src"><div class="row"><b>${esc(s.title)}</b><span class="mst ${T[s.state][0]}">${T[s.state][1]}</span></div><p>${esc(s.what)}</p>
    ${s.need.map(n => `<p class="need">${esc(n)}.</p>`).join("")}${act(s) ? `<p class="how">${esc(how(s))}</p>${act(s)}` : ""}</div>`).join(""));
}
function renderTries(L){
  $("#pic-trysec").hidden = !L.length;
  const name = t => t.kind === "auto" ? "Fax or SSTV" : PICKIND[t.kind] || t.kind;
  put($("#pic-tries"), L.length ? `<thead><tr><th>When</th><th>What</th><th>Result</th></tr></thead><tbody>` + L.slice(0, 12).map(t => `<tr><td>${esc(tstr(t.ts))}</td><td><b>${esc(name(t))}</b><br><span class="mutedc">${esc(fmtMHz(t.mhz))}</span></td>
    <td>${t.got ? `<span class="mst on">${t.got} picture${t.got === 1 ? "" : "s"}</span>` : `No picture: ${esc(t.why || "unknown reason")}`}</td></tr>`).join("") + "</tbody>" : "");
}
$("#pic-src").addEventListener("click", async e => {
  const g = e.target.closest("[data-go]"); if (g) return chooseBand(g.dataset.go);
  const b = e.target.closest("[data-fax]"); if (!b) return;
  const n = (PICSRC.find(s => s.kind === "wefax") || {}).next; if (!n) return; b.disabled = true;
  try { await postJSON("/api/recordings", {label: `${n.name} weather fax`, mhz: n.mhz, mode: "usb", decoder: "wefax", minutes: n.minutes, at: n.at}); await loadRec(); rmsg(`Set: ${n.name} weather fax, ${tstr(n.at)}. The result shows under Last tries.`); }
  catch(err) { rmsg("Couldn't set it: " + err.message, true); }
  b.disabled = false;
});
$("#picgrid").addEventListener("click", async e => {
  const d = e.target.closest("[data-picdel]"); if (!d) return;
  if (!confirm("Delete this picture?")) return;
  try { await postJSON("/api/pictures/delete", {id: d.dataset.picdel}); refreshPictures(); } catch(err) { alert("Couldn't delete it: " + err.message); }
});

// ---------- recordings ----------
let REC = null;
const rmsg = (t, err) => { const m = $("#rec-msg"); m.textContent = t || ""; m.className = "bdlg-msg" + (err ? " bad" : ""); };
const utcHM = local => { const [h, m] = local.split(":").map(Number); const d = new Date(); d.setHours(h, m, 0, 0); return `${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}`; };
const localHM = utc => { const [h, m] = utc.split(":").map(Number); const d = new Date(); d.setUTCHours(h, m, 0, 0); return d.toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"}); };
const compass = a => ["N", "NE", "E", "SE", "S", "SW", "W", "NW"][Math.round(a / 45) % 8];
VIEW_OPEN.rec = () => { rmsg("Loading…"); loadRec(); refreshPictures(); };
async function loadRec(){
  try { const [r, b] = await Promise.all([j("/api/recordings"), j("/api/baseband")]); REC = r; REC.bb = b; rmsg(""); renderRec(); }
  catch(e) { rmsg("Couldn't load: " + e.message, true); }
}
function renderRec(){
  const r = REC;
  $("#rec-list").innerHTML = r.recordings.length ? r.recordings.map(x => `<tr><td><b>${esc(x.label)}</b><br><span class="mutedc">${esc(x.mode)}${x.decoder ? " · decode " + esc(x.decoder) : ""}</span></td>
    <td>${(+x.mhz).toFixed(x.mhz < 30 ? 4 : 3)} MHz</td><td>${x.daily ? "daily " + localHM(x.daily) : "once " + tstr(x.at)} · ${x.minutes} min</td>
    <td>${x.enabled === false ? "off" : x.next ? tstr(x.next) : x.at ? "done" : "–"}</td>
    <td><button data-ren="${esc(x.id)}" data-on="${x.enabled === false ? 1 : 0}">${x.enabled === false ? "Turn on" : "Turn off"}</button> <button class="del" data-rdel="${esc(x.id)}">Delete</button></td></tr>`).join("")
    : `<tr><td colspan="5" class="mutedc">Nothing scheduled. Pick a preset below or add your own.</td></tr>`;
  $("#rec-presets").innerHTML = r.presets.map((p, i) => `<button class="btn" data-preset="${i}" title="${esc(p.note || "")}">${esc(p.label)}</button>`).join("");
  const st = r.station || {};
  $("#s-on").checked = !!st.sats; $("#s-lat").value = st.lat ?? ""; $("#s-lon").value = st.lon ?? ""; $("#s-el").value = st.min_el ?? 25;
  const tl = Object.values(r.tles || {});
  $("#s-note").textContent = `Your location stays on this Pi and is only used to work out when satellites are overhead (two decimals, about 1 km, is plenty). ` +
    (tl.length ? `Orbits from Celestrak, updated ${tl.map(t => fmtS(nowS() - t.fetched) + " ago").join(", ")}. ` : st.sats ? "Fetching orbits from Celestrak… " : "") +
    (r.bb.satdump ? "SatDump is installed: passes are turned into pictures automatically." : "SatDump isn't installed, so passes are kept as raw recordings to download and decode elsewhere (see the user guide).") +
    ` Needs a 137 MHz antenna (a V-dipole or QFH outdoors).`;
  $("#s-passes").innerHTML = st.sats ? (r.passes.length ? r.passes.map(p => `<tr><td>${esc(p.name)}</td><td>${tstr(p.aos)}</td><td>${p.max_el}°</td><td>${new Date(p.los * 1000).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit"})}</td><td>${compass(p.az_aos)} → ${compass(p.az_los)}</td></tr>`).join("")
    : `<tr><td colspan="5" class="mutedc">${st.lat == null ? "Enter your location to see passes." : "Working out passes… (the list refreshes hourly)"}</td></tr>`) : `<tr><td colspan="5" class="mutedc">Off</td></tr>`;
  $("#bb-list").innerHTML = r.bb.recordings.length ? r.bb.recordings.map(m => `<tr><td>${tstr(m.started)}</td><td>${esc(m.label || m.mhz + " MHz")}</td>
    <td>${m.seconds != null ? fmtS(m.seconds) + ", " + Math.round((m.bytes || 0) / 1e6) + " MB" : "…"}</td><td>${esc(m.state)}${m.pictures && m.pictures.length ? " · " + m.pictures.length + " pictures" : ""}${m.note ? `<br><span class="mutedc">${esc(m.note)}</span>` : ""}</td>
    <td>${m.kept ? `<a href="/api/baseband/file?file=${encodeURIComponent(m.file)}&download=1" title="8-bit I/Q (cu8) at ${m.fs / 1000} kS/s centred on ${m.mhz} MHz">Download</a>` : ""}</td></tr>`).join("")
    : `<tr><td colspan="5" class="mutedc">None yet.</td></tr>`;
}
$("#v-rec").addEventListener("click", async e => {
  const p = e.target.closest("[data-preset]");
  if (p) { const x = REC.presets[+p.dataset.preset]; $("#r-label").value = x.label; $("#r-mhz").value = x.mhz; $("#r-mode").value = x.mode; $("#r-dec").value = x.decoder || ""; $("#r-min").value = x.minutes;
    $("#r-note").textContent = (x.note ? x.note + " " : "") + "Set the time from the broadcaster's schedule, then Add."; $("#r-time").focus(); return; }
  const d = e.target.closest("[data-rdel]");
  if (d) { try { await postJSON("/api/recordings/delete", {id: d.dataset.rdel}); await loadRec(); } catch(err) { rmsg(err.message, true); } return; }
  const en = e.target.closest("[data-ren]");
  if (en) { try { await postJSON("/api/recordings/enable", {id: en.dataset.ren, enabled: en.dataset.on === "1"}); await loadRec(); } catch(err) { rmsg(err.message, true); } }
});
$("#r-mode").addEventListener("change", e => { if (e.target.value === "iq") $("#r-dec").value = ""; });
// fax and SSTV schedules are published in UTC: show what the local time entered is in UTC, so it can be checked
const showUtc = () => { const v = $("#r-time").value; $("#r-utc").textContent = v ? " = " + utcHM(v) + " UTC" : ""; };
$("#r-time").addEventListener("input", showUtc); showUtc();
$("#r-add").onclick = async () => {
  const body = {label: $("#r-label").value, mhz: parseFloat($("#r-mhz").value), mode: $("#r-mode").value, decoder: $("#r-dec").value || null,
                minutes: +$("#r-min").value || 20, daily: utcHM($("#r-time").value || "12:00")};
  if (!(body.mhz > 0)) { rmsg("Enter a frequency in MHz.", true); return; }
  try { await postJSON("/api/recordings", body); rmsg(`Added: ${body.label || body.mhz + " MHz"}, every day at ${$("#r-time").value}.`); await loadRec(); }
  catch(err) { rmsg("Couldn't add it: " + err.message, true); }
};
$("#s-save").onclick = async () => {
  const lat = $("#s-lat").value.trim(), lon = $("#s-lon").value.trim();
  if ($("#s-on").checked && (!lat || !lon)) { rmsg("Enter a latitude and longitude for satellite passes.", true); return; }
  try { await postJSON("/api/station", {lat: lat === "" ? null : +lat, lon: lon === "" ? null : +lon, sats: $("#s-on").checked, min_el: +$("#s-el").value || 25});
        rmsg($("#s-on").checked ? "Saved. Passes appear here within a minute." : "Saved."); setTimeout(loadRec, 8000); await loadRec(); }
  catch(err) { rmsg("Couldn't save: " + err.message, true); }
};
every(() => { if (VIEW === "rec" || P.sess && P.sess.decoder) refreshPictures(); }, 5000);

// ---------- media ----------
const MODE_T = {wfm: "FM", nfm: "narrow FM", am: "AM", usb: "SSB (upper)", lsb: "SSB (lower)", soundlink: "speaker link"}, modeT = m => MODE_T[m] || m || "";   // how a listener would say it
let MED = null, MQ = {t: "all", q: "", mine: false};
const MRX = id => ((MED && MED.receivers || []).find(r => r.id === id) || {}).name || id;
$("#m-read").addEventListener("click", e => readStations(e.target));
async function loadMedia(){ try { MED = await j("/api/media"); renderMedia(); } catch(e) { put($("#m-now"), `<span class="mutedc">Couldn't load: ${esc(e.message)}</span>`); } }
function mfilter(x){
  if (MQ.t !== "all" && x.type !== MQ.t) return false;
  if (MQ.mine && !(x.receivers || []).length) return false;
  const q = MQ.q.trim().toLowerCase();
  return !q || [x.label, x.station && x.station.title, x.station && x.station.line, x.what, x.mode, x.band, String(x.mhz ?? x.lo), x.decoder].join(" ").toLowerCase().includes(q);
}
function renderMedia(){
  if (!MED) return;
  document.querySelectorAll("#m-type button").forEach(b => b.setAttribute("aria-pressed", b.dataset.t === MQ.t));
  // by band, then frequency: a list in the order the stations sit on the dial is far easier to scan than "most recent first"
  const byDial = (a, b) => (a.band || "").localeCompare(b.band || "") || a.mhz - b.mhz;
  const heard = MED.heard.filter(mfilter).sort((a, b) => (b.live - a.live) || byDial(a, b)), now = heard.filter(h => h.live);
  $("#m-now-n").textContent = now.length ? `· ${now.length} in the last few minutes` : "";
  $("#m-read").hidden = !assignOf("fm") || !now.some(h => h.mode === "wfm" && !h.station);
  const md = h => ({type: h.type, mode: h.mode, decoder: h.decoder, mhz: h.mhz, label: h.label, what: "", playable: h.type !== "video" && (h.receivers || []).length > 0});
  const name = h => h.station ? h.station.title : h.label, says = h => h.station && h.station.line ? `${nowS() - h.station.line_ts > DEC_STALE_S ? "earlier: " : ""}${h.station.line}` : "";
  put($("#m-now"), now.length ? now.map(h => `<div class="mcard ${h.type}"><b>${h.type === "video" ? "" : MEDIA_ICON[h.type] + " "}${esc(name(h))}</b>${says(h) ? `
      <span class="msays">${esc(says(h))}</span>` : ""}
      <span>${[fmtMHz(h.mhz), modeT(h.mode), h.decoder, "+" + Math.round(h.peak_db) + " dB"].filter(Boolean).map(esc).join(" · ")}</span>
      <div class="row"><span>${esc(bandOf(h.band)?.short || h.band)} · seen ${agoT(h.last)}</span>${playBtn(md(h))}</div></div>`).join("")
    : `<span class="mutedc">Nothing right now${MQ.t !== "all" || MQ.q ? " that matches" : ""}. Bands are checked every minute; scan more of the places below to find more.</span>`);
  put($("#m-heard"), heard.length ? `<thead><tr><th>What</th><th>Frequency</th><th>Seen</th><th>Last</th><th></th></tr></thead><tbody>` + heard.slice(0, 120).map(h =>
      `<tr><td><span class="mtag ${h.type}">${MEDIA_ICON[h.type]}</span> <b>${esc(name(h))}</b><br><span class="mutedc">${esc(says(h) || bandOf(h.band)?.label || h.band)}</span></td>
       <td>${fmtMHz(h.mhz)}<br><span class="mutedc">${esc(modeT(h.mode))}</span></td><td>${h.times} × <span class="mutedc">since ${esc(tstr(h.first))}</span></td>
       <td>${h.live ? `<span class="mst on">now</span>` : agoT(h.last)}</td><td>${playBtn(md(h))}</td></tr>`).join("") + "</tbody>"
    : `<tbody><tr><td class="mutedc">Nothing yet. As bands are swept, stations the scanner finds where sound or pictures are carried are listed here.</td></tr></tbody>`);
  { const n = (MED.pictures || []).length; put($("#m-pics"), `Pictures received here, and what can be: <a href="#pictures">open Pictures</a>${n ? ` (last one ${agoT(MED.pictures[0].started)})` : ""}`); }
  const places = MED.places.filter(mfilter);
  const order = {audio: 0, pictures: 1, video: 2}, title = {audio: "♪ Sound", pictures: "▣ Pictures", video: "TV Video"};
  let html = "", last = null;
  const reach = p => p.scanned.length ? 0 : p.receivers.length ? 1 : 2;      // what can be heard here first
  for (const p of [...places].sort((a, b) => order[a.type] - order[b.type] || reach(a) - reach(b) || a.lo - b.lo)) {
    if (p.type !== last) { html += `<tr><th colspan="4">${title[p.type]}</th></tr>`; last = p.type; }
    const link = p.mode === "soundlink", single = link || p.tune || p.hi - p.lo < 0.02, f = link ? 5731 : p.tune || (single ? p.lo : null);
    const st = p.scanned.length ? `<span class="mst on" title="Swept as ${esc(p.scanned.map(s => bandOf(s.band)?.short || s.band).join(", "))}">scanned · ${esc(MRX(p.scanned[0].rx))}</span>`
      : p.receivers.length ? `<span class="mst can">${esc(MRX(p.receivers[0]))} can tune it</span>${p.weak ? `<br><span class="mutedc">its antenna isn't made for this</span>` : ""}` : `<span class="mst no">${p.lo < 24 ? "needs an HF receiver" : "no receiver here tunes it"}</span>`;
    let act = "";
    if (p.playable && p.receivers.length) {
      act = single ? playBtn({type: p.type, mode: p.mode, decoder: p.decoder, mhz: f, label: p.label, what: p.what, playable: true})
        : `<button class="playb" data-tune="${p.lo}" data-mode="${p.mode || "auto"}" data-dec="${p.decoder || ""}" title="Open Listen at the start of this range">Tune…</button>`;
      if (!p.scanned.length && p.bands.length) act += ` <button class="playb" data-scanband="${p.bands[0]}" data-rx="${p.receivers[0]}" title="Sweep ${esc(bandOf(p.bands[0])?.label || p.bands[0])} so stations here are found">Scan</button>`;
    }
    html += `<tr><td><b>${esc(p.label)}</b>${p.heard ? ` <span class="mst on">${p.heard} heard</span>` : ""}<br><span class="mutedc">${esc(p.what)}</span></td>
      <td>${single && !link ? fmtMHz(f) : `${fmtRange(p.lo, p.hi)}`}<br><span class="mutedc">${esc(modeT(p.mode))}${p.decoder ? " · " + esc(p.decoder) : ""}</span></td><td>${st}</td><td>${act}</td></tr>`;
  }
  put($("#m-places"), html || `<tr><td class="mutedc">No match.</td></tr>`);
}
VIEW_OPEN.media = () => loadMedia();
$("#m-type").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; MQ.t = b.dataset.t; renderMedia(); });
$("#m-q").addEventListener("input", e => { MQ.q = e.target.value; renderMedia(); });
$("#m-mine").addEventListener("change", e => { MQ.mine = e.target.checked; renderMedia(); });
$("#m-places").addEventListener("click", async e => {
  const t = e.target.closest("[data-tune]");
  if (t) { $("#l-mode").value = t.dataset.mode; $("#l-dec").value = t.dataset.dec || ""; openListen(t.dataset.tune); return; }
  const s = e.target.closest("[data-scanband]");
  if (s) { s.disabled = true;
    try { await postJSON("/api/hw/config", {device: s.dataset.rx, key: "bands", value: {band: s.dataset.scanband, on: true}}); s.textContent = "Scanning"; setTimeout(loadMedia, 1500); }
    catch(err) { s.disabled = false; alert("Couldn't add it: " + err.message); } }
});
every(() => { if (VIEW === "media") loadMedia(); }, 20000);
// ---------- police and fire ----------
let SAF = null, SNEAR = null, SQ = {c: "", q: "", all: false}, SOPEN = new Set();
const smsg = (t, bad, el) => { const e = $(el || "#s-msg"); e.textContent = t; e.classList.toggle("bad", !!bad); };
const SCAT = c => `<span class="scat ${c}">${esc(SAF.categories[c] || c)}</span>`;
const sfreq = f => (+f).toFixed(4).replace(/0$/, "") + " MHz";
const SAFE = ["police", "fire", "ems", "dispatch"];
async function loadSafety(near){
  try {
    const was = SAF && SAF.data.busy; SAF = await j("/api/channels"); renderSafety();
    if ((near || was && !SAF.data.busy) && SAF.data.ready && SAF.location) { SNEAR = await j("/api/channels/near"); renderNear(); }
    if (SAF.data.busy) setTimeout(() => { if (VIEW === "safety") loadSafety(); }, 1500);
  } catch(e) { smsg("Couldn't load: " + e.message, true); }
}
// tones heard on a channel: tap one to play only calls that carry it (tells agencies on one frequency apart)
function toneRow(r){
  const cur = parseFloat(r.tone), T = (r.tones || []).slice(0, 4);
  if (cur && !T.some(t => t[0] === cur) && r.gate) T.unshift([cur, 0]);
  return T.length ? `<div class="sub" style="margin-top:3px">Only play tone: ${T.map(t => { const on = r.gate && t[0] === cur;
    return `<button class="stone" data-stone="${r.id}" data-t="${on ? "" : t[0]}" aria-pressed="${!!on}">${t[0].toFixed(1)}${t[1] ? ` · ${t[1]}×` : ""}</button>`; }).join(" ")}</div>` : "";
}
function renderFollow(){
  const F = SAF.following, el = $("#s-fol"), n = SAF.selected.filter(r => r.followable && !r.mute && !r.steady).length;
  el.hidden = !SAF.selected.length;
  if (!F) {
    if (el.dataset.m === "off" + n) return; el.dataset.m = "off" + n; el.classList.remove("talk");
    el.innerHTML = `<div class="big">Follow your channels<small>Stops on whichever is talking, like a scanner radio. ${n ? `${n} channel${n === 1 ? "" : "s"}.` : "None of these can be followed: it needs analog, P25 or DMR channels a receiver here can tune."} The dongle's other bands, meters and sensors included, pause meanwhile.</small></div>
      <button class="btn go" id="s-go"${n ? "" : " disabled"}>▶ Follow</button>
      <select id="s-out" aria-label="Where to play"><option value="here">Play here</option><option value="pi">Play on the Pi, 1 hour</option><option value="log1">Only log calls, 1 hour</option><option value="log8">Only log calls, 8 hours</option></select>
      <span class="sfmsg" id="s-folmsg"></span>`;
    return;
  }
  const S = F.state || {}, on = S.state === "playing", talk = on && S.talking; el.dataset.m = "on"; el.classList.toggle("talk", !!talk);
  const where = F.request.quiet ? "only logging" : F.request.pi ? "on the Pi" : P.sess && P.sess.id === F.request.id ? "playing here" : "playing in another browser";
  const last = S.last_call;
  const err = S.state === "error" ? S.error : "";
  el.innerHTML = `<div class="big">${err ? "Couldn't follow" : on ? esc(S.name) : "Listening for a call…"}<small>${err ? esc(err) : on ? `${sfreq(S.mhz)}${S.text ? " · " + esc(S.text) : S.tone ? " · tone " + S.tone.toFixed(1) : ""}${talk ? "" : " · waiting for a reply"}` :
      `${S.channels != null ? `${S.channels} channels, each checked every ${Math.max(0.1, S.round_s || 0).toFixed(1)} s` : "starting"}${S.resting ? ` · ${S.resting} resting` : ""}`}${last && !on ? `<br>Last: ${esc(last.name)}, ${agoT(last.start + last.secs)}${last.text ? " · " + esc(last.text) : ""}` : ""}<br>${where}${F.request.pi || F.request.quiet ? " until " + new Date(F.request.until * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"}) : ""}</small></div>
    ${on ? `<button class="btn" id="s-skip">Skip</button>` : ""}<button class="btn" id="s-end">■ Stop</button>`;
}
function renderCalls(){
  const C = SAF.calls || []; $("#s-callbox").hidden = !C.length;
  $("#s-calls").innerHTML = C.map(c => `<div class="scall"><span><b>${esc(c.name)}</b> ${sfreq(c.mhz)}${c.tone ? " · " + c.tone.toFixed(1) : ""}${c.text ? `<br><span class="sub">${esc(c.text)}</span>` : c.kind !== "analog" ? ` · ${esc(c.kind)}` : ""}${c.kind === "DMR" ? `<span class="sub"> · no sound for DMR</span>` : ""}</span><span>${Math.max(1, Math.round(c.secs))} s · ${agoT(c.start)}</span></div>`).join("");
}
function renderSafety(){
  const d = SAF.data, L = SAF.location; renderFollow(); renderCalls();
  // once channels are picked they come first, and finding more moves down to the agencies
  { const low = SAF.selected.length > 0, box = $("#s-body"), moved = $("#s-loc").previousElementSibling === $("#s-data") && $("#s-data").previousElementSibling; if (low !== !!moved) { if (low) $("#s-nearbox").before($("#s-data"), $("#s-loc")); else box.prepend($("#s-data"), $("#s-loc")); } }
  $("#s-data").innerHTML = d.busy ? `<span>Downloading the US channel list… ${d.got_mb} MB</span>`
    : d.ready ? `<span class="sfmsg">US channel list from FCC licences, ${esc(d.date)}: ${d.channels.toLocaleString()} channels, ${d.agencies.toLocaleString()} agencies.</span><button class="playb" data-sdl>Check for a newer one</button>`
    : `<span style="flex:1 1 220px">In the US, download the channel list to find the agencies near you (about 11 MB). Elsewhere, add channels below.</span><button class="btn go" data-sdl>Download the list</button>`;
  if (d.error && !d.busy) $("#s-data").insertAdjacentHTML("beforeend", `<span class="sfmsg bad full">${esc(d.error)}</span>`);
  $("#s-loc").hidden = !d.ready; $("#s-sat").hidden = !SAF.station;
  if (L && document.activeElement !== $("#s-q") && !$("#s-q").value) $("#s-q").placeholder = `Now: ${L.label} (ZIP, or Town, ST)`;
  if (L && !$("#s-mi").dataset.set) { const o = [...$("#s-mi").options].find(o => +o.value === L.miles); if (o) $("#s-mi").value = o.value; $("#s-mi").dataset.set = 1; }
  $("#s-nearbox").hidden = !(d.ready && L);
  const S = SAF.selected, heard = S.filter(r => r.last).length;
  $("#s-sel-n").textContent = S.length ? `· ${S.length}, ${heard} heard · ${SAF.ranges.length} range${SAF.ranges.length === 1 ? "" : "s"} swept` : "";
  const same = {}; for (const r of S) (same[r.mhz] = same[r.mhz] || []).push(r.agency);
  put($("#s-sel"), S.map(r => {
    const mode = [...r.modes].map(m => SAF.modes[m]).join(" or "), sh = same[r.mhz].filter(a => a !== r.agency);
    const st = r.live ? `<span class="mst on">on now</span>` : r.last ? `heard ${agoT(r.last)} · ${r.n}×` : r.steady ? "always on: data or interference" : r.band ? "not heard yet" : r.receiver ? "not swept" : "no receiver here tunes it";
    return `<div class="srow${r.live ? " live" : ""}${r.mute ? " muted" : ""}"><div><b>${esc(r.agency)}</b> ${SCAT(r.cat)}<div class="sub">${sfreq(r.mhz)} · ${esc(mode)}${r.tone ? (/NAC/i.test(r.tone) ? " · " : " · tone ") + esc(r.tone) : ""}${sh.length ? " · shared with " + esc(sh.join(", ")) : ""}</div><div class="sub">${st}${r.mute ? " · skipped when following" : ""}</div>${toneRow(r)}</div>
      <div class="act">${r.playable ? playBtn({type: "audio", mode: "nfm", mhz: r.mhz, label: r.agency, what: "Listen to this channel", playable: true}) : r.receiver ? `<span class="sfmsg">can't play ${esc(mode)}</span>` : ""}${r.followable ? `<button class="rm" data-smute="${r.id}" aria-pressed="${!!r.mute}" title="${r.mute ? "Following skips this channel: tap to include it" : "Skip this channel when following"}" aria-label="${r.mute ? "Include" : "Skip"} ${esc(r.agency)} ${sfreq(r.mhz)} when following">${icon(r.mute ? "mute" : "vol")}</button>` : ""}<button class="rm" data-srm="${r.id}" aria-label="Remove ${esc(r.agency)} ${sfreq(r.mhz)}">${icon("x")}</button></div></div>`;
  }).join("") || `<span class="mutedc">None yet. ${d.ready ? (L ? "Add agencies from the list below." : "Set your location to see the agencies near you.") : ""} The scanner then watches their channels, and the ones it hears move to the top.</span>`);
}
function renderNear(){
  if (!SNEAR) return;
  document.querySelectorAll("#s-cat button").forEach(b => b.setAttribute("aria-pressed", b.dataset.c === SQ.c));
  const q = SQ.q.trim().toLowerCase(), hit = c => !SQ.c || c === SQ.c || (c === "dispatch" && SQ.c !== "ems");
  const L = SNEAR.agencies.filter(a => (SQ.c ? a.cats.some(hit) : SQ.all || a.cats.some(c => c !== "other")) &&
    (!q || [a.agency, a.town, a.state, ...a.channels.map(c => c.mhz)].join(" ").toLowerCase().includes(q)));
  $("#s-near-n").textContent = `· ${L.length} within ${SNEAR.location.miles} miles`;
  const can = f => SAF.tunable.some(r => r[0] <= f && f <= r[1]);
  $("#s-near").innerHTML = L.slice(0, 150).map(a => {
    const id = a.agency + "|" + a.state, n = a.channels.filter(c => c.picked).length, all = a.channels.every(c => c.trunk);
    return `<details class="sfag" data-ag="${esc(id)}"${SOPEN.has(id) ? " open" : ""}><summary><div class="srow"><div><b>${esc(a.agency)}</b> ${a.cats.filter(c => a.safety ? SAFE.includes(c) : true).map(SCAT).join(" ")}
      <div class="sub">${esc(a.town)}, ${esc(a.state)} · ${a.miles < 1 ? "under 1 mile" : Math.round(a.miles) + " mi"} · ${a.channels.length} channel${a.channels.length === 1 ? "" : "s"}${n ? ` · <b>${n} added</b>` : ""} ▾</div></div>
      <div class="act">${all ? `<span class="sfmsg">trunked</span>` : `<button class="playb" data-spick="${n ? 0 : 1}">${n ? "Remove" : "Add"}</button>`}</div></div></summary>
      <div class="sfch">${a.channels.map(c => `<label><input type="checkbox" data-sch="${c.mhz}"${c.picked ? " checked" : ""}${c.trunk ? " disabled" : ""}> <span>${sfreq(c.mhz)} ${SCAT(c.cat)} ${esc([...c.modes].map(m => SAF.modes[m]).join(" or "))}
        <span class="mutedc">${[c.kind === "b" ? "base or repeater" : "radios in vehicles or hands", c.trunk ? "trunked" : "", c.lapsed ? `licence ran out ${c.lapsed}` : "", can(c.mhz) ? "" : "no receiver here tunes it", c.call].filter(Boolean).map(esc).join(" · ")}</span></span></label>`).join("")}</div></details>`;
  }).join("") + (L.length > 150 ? `<p class="mutedc">Showing the nearest 150: search, or choose a shorter distance.</p>` : "") || `<span class="mutedc">None match.</span>`;
}
async function safDo(what, body, el){
  try { const r = await postJSON("/api/channels/" + what, body); smsg(r.note || "", false, el); await loadSafety(what !== "data"); return r; }
  catch(e) { smsg(e.message, true, el); await loadSafety(); }
}
VIEW_OPEN.safety = () => loadSafety(true);
$("#s-data").addEventListener("click", e => { if (e.target.closest("[data-sdl]")) safDo("data", {}); });
$("#s-loc").addEventListener("submit", async e => { e.preventDefault(); smsg("Looking…"); if (await safDo("location", {q: $("#s-q").value.trim(), miles: +$("#s-mi").value})) { $("#s-q").value = ""; renderSafety(); smsg("Your location stays on this scanner."); } });
$("#s-sat").onclick = () => safDo("location", {station: true, miles: +$("#s-mi").value});
$("#s-sel").addEventListener("click", e => { const b = e.target.closest("[data-srm]"); if (b) { b.disabled = true; safDo("remove", {ids: [+b.dataset.srm]}); } });
$("#s-sel").addEventListener("click", e => {
  const m = e.target.closest("[data-smute]"), t = e.target.closest("[data-stone]");
  if (m) { m.disabled = true; safDo("set", {id: +m.dataset.smute, mute: m.getAttribute("aria-pressed") !== "true"}); }
  if (t) { t.disabled = true; const r = SAF.selected.find(x => x.id === +t.dataset.stone); safDo("set", {id: r.id, tone: t.dataset.t || r.tone, gate: !!t.dataset.t}); }
});
$("#s-fol").addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  b.disabled = true;
  try {
    if (b.id === "s-go") { const o = $("#s-out").value; await followStart(o); }
    if (b.id === "s-skip") await postJSON("/api/audio/skip", {});
    if (b.id === "s-end") { if (P.sess && P.sess.mode === "follow") await listenStop(true); else await postJSON("/api/audio/stop", {}); }
    await loadSafety();
  } catch(err) { b.disabled = false; const m = $("#s-folmsg"); if (m) { m.textContent = err.message; m.classList.add("bad"); } }
});
async function followStart(o, what, more){
  if (o === "here") soundOn(); else soundOff();
  await listenStop(false);
  let s;
  try { s = await postJSON("/api/audio/start", {...more, mode: "follow", what, pi: o === "pi", quiet: o.startsWith("log"), minutes: o === "log8" ? 480 : 60}); }
  catch(e) { startFailed(); throw e; }
  if (o !== "here") { P.sess = null; $("#pbar").hidden = true; return; }
  P.sess = s; $("#pbar").hidden = false; $("#p-what").textContent = s.label; $("#p-sub").textContent = "starting…";
  P.poll = setInterval(listenPoll, 1000);
  playStream(s).catch(e => { if (e.name !== "AbortError") $("#p-sub").textContent = "stopped: " + e.message; });
}
$("#s-near").addEventListener("toggle", e => { const d = e.target.closest("[data-ag]"); if (d) SOPEN[d.open ? "add" : "delete"](d.dataset.ag); }, true);
const sagency = el => { const [agency, state] = el.closest("[data-ag]").dataset.ag.split("|"); return {agency, state}; };
$("#s-near").addEventListener("click", e => { const b = e.target.closest("[data-spick]"); if (b) { e.preventDefault(); b.disabled = true; safDo("pick", {...sagency(b), on: b.dataset.spick === "1"}); } });
$("#s-near").addEventListener("change", e => { const c = e.target.closest("[data-sch]"); if (c) { c.disabled = true; safDo("pick", {...sagency(c), mhz: +c.dataset.sch, on: c.checked}); } });
$("#s-cat").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { SQ.c = b.dataset.c; renderNear(); } });
$("#s-find").addEventListener("input", e => { SQ.q = e.target.value; renderNear(); });
$("#s-all").addEventListener("change", e => { SQ.all = e.target.checked; renderNear(); });
$("#s-add").addEventListener("submit", async e => { e.preventDefault(); if (await safDo("add", {mhz: $("#s-mhz").value.trim(), agency: $("#s-name").value, cat: $("#s-kind").value}, "#s-addmsg")) { $("#s-mhz").value = $("#s-name").value = ""; } });
$("#s-csv").addEventListener("change", async e => { const f = e.target.files[0]; e.target.value = ""; if (f) safDo("import", {csv: await f.text()}, "#s-addmsg"); });
every(() => { if (VIEW === "safety") loadSafety(); }, 15000);
every(() => { if (VIEW === "safety" && SAF && SAF.following) loadSafety(); }, 1000);
