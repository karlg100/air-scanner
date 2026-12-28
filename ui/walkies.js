// The Walkie-talkies page: scan the handhelds' channels, listen, and play back the recorded conversations (walkies.py).
let WT = null, WPLAY = null;
const WSND = new Audio(); WSND.preload = "none";
const wmsg = (t, bad) => { const e = $("#w-addmsg"); e.textContent = t; e.classList.toggle("bad", !!bad); };
const wlen = s => s < 60 ? Math.max(1, Math.round(s)) + " s" : `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")} min`;
const wno = c => c.group === "frs" ? +c.name.split(" ")[1] : 99;           // FRS channels by their number, the rest by frequency
async function loadWalkies(){
  try { WT = await j("/api/walkies"); WT.channels.sort((a, b) => wno(a) - wno(b) || a.mhz - b.mhz); renderWalkies(); } catch(e) { wmsg("Couldn't load: " + e.message, true); }
}
const wscan = () => WT.channels.filter(c => c.on && !c.muted && c.receiver);
function renderWscan(){
  const F = WT.following, el = $("#w-fol"), n = wscan().length;
  if (!F) {
    if (el.dataset.m === "off" + n) return; el.dataset.m = "off" + n; el.classList.remove("talk");
    el.innerHTML = `<div class="big">Scan the walkie-talkie channels<small>Stops on whoever talks, waits a moment for the answer, and moves on. ${n ? `${n} channels.` : "No channel that a receiver here can tune is switched on."} The receiver's sweeps, sensors and aircraft pause meanwhile.</small></div>
      <button class="btn go" id="w-go"${n ? "" : " disabled"}>▶ Scan</button>
      <select id="w-out" aria-label="Where to play"><option value="here">Play here</option><option value="pi">Play on the Pi, 1 hour</option><option value="log1">No sound, 1 hour</option><option value="log8">No sound, 8 hours</option></select>
      <label class="chk"><input type="checkbox" id="w-rec"${WT.settings.record ? " checked" : ""}> Record conversations</label><span class="sfmsg" id="w-folmsg"></span>`;
    return;
  }
  const O = F.request.only, S = F.state || {}, on = S.state === "playing", talk = on && S.talking, R = F.request, err = S.state === "error" ? S.error : ""; el.dataset.m = "on"; el.classList.toggle("talk", !!talk);
  const where = R.quiet ? "no sound" : R.pi ? "on the Pi" : P.sess && P.sess.id === R.id ? "playing here" : "playing in another browser";
  put(el, `<div class="big">${err ? "Couldn't scan" : on ? esc(S.name) : "Waiting for someone to talk…"}<small>${err ? esc(err) : on ? `${sfreq(S.mhz)}${S.text ? " · " + esc(S.text) : S.tone ? ` · code ${S.tone.toFixed(1)} Hz` : S.dcs ? " · code DCS " + esc(S.dcs) : ""}${talk ? "" : " · waiting for the answer"}` :
      S.channels != null ? O ? `${esc((WT.channels.find(c => c.mhz === O.mhz) || {title: sfreq(O.mhz)}).title)}, ${O.code ? "only code " + esc(O.code) : "any code"}${S.resting ? " · left alone for a moment" : ""}` : `${S.channels} channels, each checked every ${Math.max(0.1, S.round_s || 0).toFixed(1)} s${S.resting ? ` · ${S.resting} left out for now (busy, but nobody speaking)` : ""}` : "starting"}<br>${where}${R.record ? " · recording" : " · not recording"}${R.pi || R.quiet ? " until " + new Date(R.until * 1000).toLocaleTimeString([], {hour: "numeric", minute: "2-digit"}) : ""}</small></div>
    ${on ? `<button class="btn" id="w-skip">Skip</button>` : ""}<button class="btn" id="w-end">■ Stop</button>`);
}
function renderWalkies(){
  if (!WT.following) $("#w-fol")._html = null;
  renderWscan();
  const S = WT.following && WT.following.state || {}, by = {}; for (const c of WT.channels) (by[c.group] = by[c.group] || []).push(c);
  const chip = c => `<button class="wch${S.state === "playing" && Math.abs(S.mhz - c.mhz) < 1e-5 ? " now" : ""}" data-wm="${c.mhz}" aria-pressed="${!c.muted}"${c.receiver ? "" : " disabled"} title="${c.receiver ? c.muted ? "Left out: tap to scan it" : "Tap to leave it out" : "No receiver here tunes it"}"><b>${esc(c.name)}</b><span>${(+c.mhz).toFixed(4)}</span><small>${c.codes.length ? "code set · " : ""}${c.last ? `${c.n}× · ${agoT(c.last)}` : "not heard"}</small></button>`;
  const own = by.own || [];
  put($("#w-groups"), WT.groups.map(g => `<div class="wgrp"><label class="chk"><input type="checkbox" data-wg="${g.key}"${g.on ? " checked" : ""}> <b>${esc(g.title)}</b></label> <span class="sfmsg">${esc(g.about)}.</span>${g.on ? `<div class="wgrid">${(by[g.key] || []).map(chip).join("")}</div>` : ""}</div>`).join("") +
    (own.length ? `<div class="wgrp"><b>Your own</b><div class="wgrid">${own.map(c => `<div class="wown">${chip(c)}<button class="rm" data-wx="${c.mhz}" aria-label="Remove ${esc(c.name)}">${icon("x")}</button></div>`).join("")}</div></div>` : ""));
  { const ch = $("#w-ch"), cd = $("#w-code"), a = ch.value, b = cd.value, opt = (v, t) => `<option value="${esc(v)}">${esc(t)}</option>`;
    if (document.activeElement !== ch && put(ch, WT.channels.filter(c => c.receiver && (c.on || c.group === "frs")).map(c => opt(c.mhz, `${c.title} · ${(+c.mhz).toFixed(4)}`)).join(""))) { ch.value = a || "462.5625"; if (ch.selectedIndex < 0) ch.selectedIndex = 0; }
    const h = (WT.channels.find(c => c.mhz === +ch.value) || {}).heard_codes || [], lab = k => (WT.codes.find(x => x[0] === k) || [k, k])[1];
    if (document.activeElement !== cd && put(cd, opt("", "Any code") + (h.length ? `<optgroup label="Heard on this channel">${h.map(([k, n]) => opt(k, `${lab(k)} · ${n}×`)).join("")}</optgroup>` : "") + `<optgroup label="All codes">${WT.codes.map(c => opt(c[0], c[1])).join("")}</optgroup>`)) { cd.value = b; if (cd.selectedIndex < 0) cd.selectedIndex = 0; }
    put($("#w-codes"), WT.channels.filter(c => c.codes.length).map(c => `<div class="sub">Scans play ${esc(c.title)} only with ${c.codes.map(k => `<button class="stone" data-wc="${esc(k)}" data-f="${c.mhz}" aria-pressed="true" title="Tap to drop this code">${esc(lab(k))} ✕</button>`).join(" ")}</div>`).join("")); }
  $("#w-n").textContent = WT.recordings ? `· ${WT.recordings} recorded, ${WT.mb} MB` : ""; $("#w-clear").hidden = !WT.calls.length;
  put($("#w-calls"), WT.calls.map(c => `<div class="srow${WPLAY === c.id ? " live" : ""}"><div><b>${esc(c.name)}</b> <span class="sfmsg">${sfreq(c.mhz)}</span><div class="sub">${tstr(c.start)} · ${wlen(c.secs)}${c.code ? ` · code ${esc(c.code)}` : ""}${c.text ? " · " + esc(c.text) : c.kind !== "analog" ? " · " + esc(c.kind) : ""}${c.kind === "DMR" ? " · no sound for DMR" : !c.played ? " · another code, not played" : c.voice ? "" : " · no speech: a tone, data or just the button"}</div></div>
      <div class="act">${c.file ? `<button class="playb" data-wp="${c.id}">${WPLAY === c.id ? "■ Stop" : "▶ Play"}</button><a class="playb" href="/api/walkies/audio?file=${encodeURIComponent(c.file)}&download=1" download>Save</a>` : ""}${c.key ? `<button class="playb" data-wonly="${c.id}" title="Listen to this channel with this privacy code only">Only this code</button>` : ""}<button class="rm" data-wdel="${c.id}" aria-label="Delete this one">${icon("x")}</button></div></div>`).join("") ||
    `<span class="mutedc">None yet. Start a scan: every conversation heard is listed here, with its recording.</span>`);
}
const wstop = () => { WSND.pause(); WPLAY = null; if (WT) renderWalkies(); };
WSND.addEventListener("ended", wstop);
$("#w-calls").addEventListener("click", async e => {
  const o = e.target.closest("[data-wonly]"), p = e.target.closest("[data-wp]"), d = e.target.closest("[data-wdel]");
  if (p) {
    const c = WT.calls.find(x => x.id === +p.dataset.wp);
    if (WPLAY === c.id) return wstop();
    if (navigator.audioSession) navigator.audioSession.type = "playback";
    WPLAY = c.id; WSND.src = `/api/walkies/audio?file=${encodeURIComponent(c.file)}`;
    WSND.play().catch(err => { if (err.name !== "AbortError") { wstop(); wmsg("Couldn't play it: " + err.message, true); } });
    renderWalkies();
  }
  if (o) { const c = WT.calls.find(x => x.id === +o.dataset.wonly); await wone(c.mhz, c.key); }
  if (d) { d.disabled = true; if (WPLAY === +d.dataset.wdel) wstop(); await wdo("delete", {ids: [+d.dataset.wdel]}); }
});
$("#w-clear").onclick = async e => { if (!armed(e.currentTarget, "Delete all of them?")) return; wstop(); await wdo("delete", {all: true}); };
async function wdo(what, body){
  try { await postJSON("/api/walkies/" + what, body); wmsg(""); await loadWalkies(); return true; } catch(e) { wmsg(e.message, true); await loadWalkies(); return false; }
}
$("#w-groups").addEventListener("change", e => { const g = e.target.closest("[data-wg]"); if (g) wdo("set", {group: g.dataset.wg, on: g.checked}); });
$("#w-groups").addEventListener("click", e => {
  const m = e.target.closest("[data-wm]"), x = e.target.closest("[data-wx]");
  if (m) wdo("set", {mhz: +m.dataset.wm, mute: m.getAttribute("aria-pressed") === "true"});
  if (x) wdo("set", {remove: +x.dataset.wx});
});
$("#w-add").addEventListener("submit", async e => { e.preventDefault(); if (await wdo("set", {add: $("#w-mhz").value.trim(), name: $("#w-name").value})) $("#w-mhz").value = $("#w-name").value = ""; });
$("#w-fol").addEventListener("change", e => { if (e.target.id === "w-rec") wdo("set", {record: e.target.checked}); });
$("#w-fol").addEventListener("click", async e => {
  const b = e.target.closest("button"); if (!b) return;
  b.disabled = true;
  try {
    if (b.id === "w-go") { wstop(); await followStart($("#w-out").value, "walkies"); }
    if (b.id === "w-skip") await postJSON("/api/audio/skip", {});
    if (b.id === "w-end") { if (P.sess && P.sess.mode === "follow") await listenStop(true); else await postJSON("/api/audio/stop", {}); }
    await loadWalkies();
  } catch(err) { b.disabled = false; const m = $("#w-folmsg"); if (m) { m.textContent = err.message; m.classList.add("bad"); } }
});
async function wone(mhz, code){                                       // stay on one channel, with one privacy code or any
  const m = $("#w-onemsg"); m.textContent = ""; m.classList.remove("bad"); wstop();
  try { await followStart("here", "walkies", {mhz, code}); await loadWalkies(); scrollTo({top: 0, behavior: "smooth"}); } catch(e) { m.textContent = e.message; m.classList.add("bad"); }
}
$("#w-one").addEventListener("submit", e => { e.preventDefault(); wone(+$("#w-ch").value, $("#w-code").value); });
$("#w-ch").addEventListener("change", e => { e.target.blur(); renderWalkies(); });
$("#w-keep").onclick = () => { if (!$("#w-code").value) { $("#w-onemsg").textContent = "Choose a code first."; return; } $("#w-onemsg").textContent = ""; wdo("set", {mhz: +$("#w-ch").value, code: $("#w-code").value}); };
$("#w-codes").addEventListener("click", e => { const b = e.target.closest("[data-wc]"); if (b) wdo("set", {mhz: +b.dataset.f, code: b.dataset.wc, on: false}); });
VIEW_OPEN.walkies = loadWalkies;
every(() => { if (VIEW === "walkies") loadWalkies(); }, 10000);
every(() => { if (VIEW === "walkies" && WT && WT.following) loadWalkies(); }, 1000);
