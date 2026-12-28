// Listening: AM, FM and SSB sound in this browser (Web Audio) or on the Pi's speaker.
const P = {ctx: null, gain: null, out: null, ctrl: null, t: 0, sess: null, poll: null};
// Phones and tablets start sound only inside a tap, before anything is waited for: call this first in the tap's handler.
// iPhones and iPads also mute a page's sound in silent mode, unless the page says that playing sound is what it's for.
function soundOn(){
  if (navigator.audioSession) navigator.audioSession.type = "playback";
  if (!P.ctx) { P.ctx = new (window.AudioContext || window.webkitAudioContext)(); P.gain = P.ctx.createGain(); P.gain.connect(P.ctx.destination); P.ctx.onstatechange = soundState; }
  if (P.ctx.state !== "running") P.ctx.resume().catch(() => {});
}
function soundOff(){                                                 // lets other apps' sound come back
  if (P.ctx) P.ctx.suspend().catch(() => {});
  if (navigator.audioSession) navigator.audioSession.type = "auto";
}
// Blocked by the browser, or interrupted by a call or the lock screen: offer a button, since only a tap can bring it back.
const soundState = () => { $("#p-on").hidden = !P.ctrl || P.ctx.state === "running"; };
$("#p-on").onclick = soundOn;
document.addEventListener("visibilitychange", () => { if (!document.hidden && P.ctrl) soundOn(); });
const lmsg = (t, err) => { const m = $("#l-msg"); m.textContent = t; m.classList.toggle("bad", !!err); };
function openListen(mhz){
  const r = $("#listenbtn").getBoundingClientRect(); if (mhz) $("#l-mhz").value = mhz;
  placePop($("#lpop"), r.right - 384, r.bottom + 8); $("#listenbtn").setAttribute("aria-expanded", "true"); $("#l-mhz").focus(); $("#l-mhz").select(); refreshListenRx();
}
$("#listenbtn").onclick = () => $("#lpop").hidden ? openListen() : closePops();
async function refreshListenRx(){
  const mhz = parseFloat($("#l-mhz").value); const sel = $("#l-rx"), cur = sel.value;
  if (!(mhz > 0)) return;
  try {
    const r = await j(`/api/audio/receivers?mhz=${mhz}`);
    sel.innerHTML = `<option value="">Automatic</option>` + r.receivers.map(d => `<option value="${d}">${esc(rxName(d))}</option>`).join("");
    if ([...sel.options].some(o => o.value === cur)) sel.value = cur;
    lmsg(r.receivers.length ? "The receiver pauses its sweeps while it plays." : `No receiver here can play ${mhz} MHz.`, !r.receivers.length);
  } catch(e) {}
}
$("#l-mhz").addEventListener("change", refreshListenRx);
$("#l-mhz").addEventListener("keydown", e => { if (e.key === "Enter") $("#l-play").click(); });
$("#l-play").onclick = () => listenStart(parseFloat($("#l-mhz").value), $("#l-mode").value, false);
$("#l-pi").onclick = () => listenStart(parseFloat($("#l-mhz").value), $("#l-mode").value, true);
$("#p-stop").onclick = () => listenStop(true);
$("#p-ch").onchange = async e => {
  if (!P.sess) return;
  try { await postJSON("/api/audio/channel", {id: P.sess.id, channel: +e.target.value}); } catch(err) { $("#p-sub").textContent = "Couldn't change the channel: " + err.message; }
};
$("#p-vol").oninput = e => { if (P.gain) P.gain.gain.value = +e.target.value; };
async function listenStart(mhz, mode, pi, decoder){
  if (!(mhz > 0)) { openListen(); lmsg("Enter a frequency in MHz.", true); return; }
  $("#l-mhz").value = mhz;
  if (mode && [...$("#l-mode").options].some(o => o.value === mode)) $("#l-mode").value = mode;
  if (decoder !== undefined) $("#l-dec").value = decoder || "";
  if (pi) soundOff(); else soundOn();
  await listenStop(false);
  let s;
  try { s = await postJSON("/api/audio/start", {mhz, mode, rx: $("#l-rx").value || null, pi, minutes: +$("#l-min").value || 30,
                                              squelch: $("#l-sq").checked ? null : false, decoder: decoder !== undefined ? decoder : ($("#l-dec").value || null)}); }
  catch(e) { startFailed(); openListen(mhz); lmsg("Couldn't start: " + e.message, true); return; }
  P.sess = s; $("#lpop").hidden = true;
  $("#pbar").hidden = false; $("#p-chan").hidden = true; $("#p-ch").innerHTML = "";
  $("#p-what").textContent = `${(+s.mhz).toFixed(s.mhz < 30 ? 4 : 3)} MHz`;
  $("#p-sub").textContent = `${s.label} · ${s.rx_name}${pi ? " · Pi speaker" : ""} · starting…`;
  lmsg(pi ? `Playing on the Pi for ${$("#l-min").value} min.` : "Playing here.");
  clearInterval(P.poll); P.poll = setInterval(listenPoll, 2000);
  if (s.decoder) { if (VIEW !== "rec") setView("rec"); else refreshPictures(); }                 // where the picture will show, and what it is waiting for
  if (!pi) playStream(s).catch(e => { if (e.name !== "AbortError") lmsg("Playback stopped: " + e.message, true); });
}
// When to start the next piece of sound, or null to leave it out. After it ran dry: a cushion first, larger each time. Too much queued, because a
// delay is being caught up: leave pieces out until it's back to normal. Never start one before the last has ended, or they'd play on top of each other.
function cue(P, now, len){
  if (P.t < now + .02) { P.t = now + P.cush; P.cush = Math.min(1.5, P.cush * 1.5); }
  if (P.t > now + 2.5) P.skip = true; else if (P.t < now + 1.6) P.skip = false;
  if (P.skip) return null;
  const at = P.t; P.t += len; return at;
}
async function playStream(s){
  P.gain.gain.value = +$("#p-vol").value;
  const ctrl = new AbortController(); P.ctrl = ctrl; P.t = 0; P.skip = false; P.cush = s.mode === "soundlink" ? .8 : .3;
  const out = P.out = P.ctx.createGain(); out.connect(P.gain);       // this stream's own output, so stopping it also drops what's queued
  setTimeout(soundState, 1000);                                      // a moment to start before saying it's blocked
  const r = await fetch(`/api/audio/stream?id=${encodeURIComponent(s.id)}`, {signal: ctrl.signal});
  if (!r.ok) throw new Error(await r.text());
  const rate = +r.headers.get("X-Audio-Rate") || s.fs, reader = r.body.getReader();
  let carry = null;
  for (;;) {
    const {value, done} = await reader.read(); if (done) break;
    let bytes = value;
    if (carry) { const b = new Uint8Array(carry.length + value.length); b.set(carry); b.set(value, carry.length); bytes = b; carry = null; }
    const n = bytes.length >> 1; if (bytes.length & 1) carry = bytes.slice(bytes.length - 1);
    if (!n || P.ctx.state !== "running") continue;                   // no sound yet: skip, or it would all play at once later
    const dv = new DataView(bytes.buffer, bytes.byteOffset, n * 2), f = new Float32Array(n);
    for (let i = 0; i < n; i++) f[i] = dv.getInt16(i * 2, true) / 32768;
    const buf = P.ctx.createBuffer(1, n, rate); buf.getChannelData(0).set(f);
    const at = cue(P, P.ctx.currentTime, n / rate); if (at === null) continue;
    const src = P.ctx.createBufferSource(); src.buffer = buf; src.connect(out); src.start(at);
  }
}
// The next one couldn't start, and what played before has lost its sound here: end that too, unless it's the Pi's own speaker, which plays on.
function startFailed(){
  soundOff();
  if (P.sess && P.sess.pi) { clearInterval(P.poll); P.poll = setInterval(listenPoll, 2000); } else listenStop(true);
}
async function listenStop(tell){
  if (P.ctrl) { P.ctrl.abort(); P.ctrl = null; P.out.disconnect(); }
  clearInterval(P.poll); P.poll = null;
  if (!tell) return;
  const s = P.sess; P.sess = null; $("#pbar").hidden = true; soundOff();                 // before waiting: the next Listen may start meanwhile
  if (s) { try { await postJSON("/api/audio/stop", {id: s.id}); } catch(e) {} }
}
async function listenPoll(){
  const s = P.sess; if (!s) return;
  let a; try { a = await j("/api/audio"); } catch(e) { return; }
  if (P.sess !== s) return;                                          // stopped, or another one started, while asking
  if (!a.active || !a.request || a.request.id !== s.id) { listenStop(false); P.sess = null; $("#pbar").hidden = true; soundOff(); return; }
  const st = a.state || {};
  if (st.state === "error") { $("#p-sub").textContent = "error: " + st.error; return; }
  const lvl = st.level_db != null ? Math.max(0, Math.min(100, (st.level_db + 60) * 2)) : 0;
  $("#p-lvl").style.width = lvl + "%";
  if (P.sess.mode === "follow") {
    const on = st.state === "playing"; $("#p-dot").classList.toggle("closed", !(on && st.talking)); if (!on) $("#p-lvl").style.width = 0;
    $("#p-what").textContent = on ? st.name : P.sess.label; $("#p-sub").textContent = on ? `${(+st.mhz).toFixed(4).replace(/0$/, "")} MHz${st.text ? " · " + st.text : st.tone ? " · tone " + st.tone.toFixed(1) : st.dcs ? " · DCS " + st.dcs : ""}` : "listening for a call…"; return;
  }
  if (P.sess.mode === "soundlink") {
    const on = st.state === "playing"; $("#p-dot").classList.toggle("closed", !(on && st.talking)); if (!st.talking) $("#p-lvl").style.width = 0;
    $("#p-sub").textContent = `${P.sess.label} · ${P.sess.rx_name}${P.sess.pi ? " · Pi speaker" : ""} · ${!on ? "starting…" : st.talking ? st.half ? "playing, with holes in the speakers' sound: the soundbar sends half of it on a channel too far away" : "playing" : "no music on it right now"}`;
    const sel = $("#p-ch"), ch = st.id === P.sess.id && st.channels || [], html = `<option value="0">All</option>` + ch.map(c => `<option value="${+c.id}">${esc(c.name)}</option>`).join("");
    if (ch.length && sel.childElementCount !== ch.length + 1) { sel.innerHTML = html; sel.value = a.request.channel || 0; }
    $("#p-chan").hidden = !ch.length; return;
  }
  $("#p-dot").classList.toggle("closed", st.squelch_open === false || st.state !== "playing");
  if (P.sess.decoder && st.state === "playing") { $("#p-sub").textContent = `${P.sess.label} · ${P.sess.rx_name}${P.sess.pi ? " · Pi speaker" : ""} · ${decSays(st.pictures)}`; return; }
  const T = st.station || a.station; if (T && T.title) { $("#p-what").textContent = T.title + (T.line ? " · " + T.line : ""); $("#p-what").title = $("#p-what").textContent; }
  $("#p-sub").textContent = `${T && T.title ? (+P.sess.mhz).toFixed(P.sess.mhz < 30 ? 4 : 1) + " MHz · " : ""}${a.request && P.sess.label} · ${P.sess.rx_name}${P.sess.pi ? " · Pi speaker" : ""} · ${st.state === "playing" ? st.digital ? st.digital : (st.squelch_open === false ? "squelch closed" : "playing") : "starting…"}`;
}
