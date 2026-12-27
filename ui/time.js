// The Scan time dialog: how each receiver divides its time over sweeping, listening and surveys. The shares always add up to
// 100%: raising one takes from those that weren't set by hand. The server side is timeshare.py.
let TM = null, TRX = store.get("timeRx", ""), TD = null;     // /api/time, the receiver shown, the changes not saved yet
const tRx = () => TM && TM.receivers.find(r => r.id === TRX);
const tPct = v => v < 0.05 ? "0" : v < 9.95 ? v.toFixed(1).replace(/\.0$/, "") : String(Math.round(v));
const tEvery = s => s < 90 ? Math.round(s) + " s" : s < 5400 ? +(s / 60).toFixed(s < 600 ? 1 : 0) + " min" : (s / 3600).toFixed(1) + " h";
const tColor = (j, i) => j.kind === "sweep" ? "#8a94a3" : j.kind === "task" ? ["#2f9e8f", "#8b6fd8", "#d08a2e"][i % 3] : bandColor(j.band);
const tMsg = (t, bad) => { const m = $("#t-msg"); m.textContent = t || ""; m.classList.toggle("bad", !!bad); };
async function openTime(rx){
  if (rx) TRX = rx; if (!$("#timedlg").open) $("#timedlg").showModal(); $("#timedlg").focus(); tMsg("");
  try { await loadTime(true); } catch(e) { tMsg("Couldn't load it: " + e.message, true); }
}
async function loadTime(build){
  TM = await j("/api/time"); if (!tRx()) TRX = ((TM.receivers.find(r => r.jobs.some(q => q.kind === "listen")) || TM.receivers[0]) || {}).id || "";
  if (!TD || TD.rx !== TRX) tDraft(); else if (!TD.dirty) tDraft();
  build || !tSameJobs() ? buildTime() : paintTime();
}
function tDraft(){
  const r = tRx(); TD = r ? {rx: r.id, dirty: false, held: [], share: Object.fromEntries(r.jobs.map(q => [q.id, q.share])), turn: Object.fromEntries(r.jobs.map(q => [q.id, q.turn_s])), turnSet: {}, every: Object.fromEntries(r.bands.map(b => [b.id, b.every])), everySet: {}} : null;
}
const tSameJobs = () => { const r = tRx(); return !!r && $$("#t-jobs .tj").map(e => e.dataset.j).join() === r.jobs.map(q => q.id).join(); };
// Give job `id` v percent. Jobs set by hand keep theirs; the rest share what's left in the proportion they had.
function tSet(id, v){
  const S = TD.share, floor = k => k === "sweep" ? TM.min_sweep : 0; TD.held = TD.held.filter(k => k !== id); let free;
  for (;;) { free = Object.keys(S).filter(k => k !== id && !TD.held.includes(k) && S[k] > 0); if (free.length || !TD.held.length) break; TD.held.shift(); }
  if (!free.length) return;
  const held = TD.held.reduce((a, k) => a + S[k], 0), room = 100 - held - free.reduce((a, k) => a + Math.max(floor(k), .3), 0); v = clamp(v, floor(id), Math.max(floor(id), room));
  let left = 100 - held - v; const low = []; S[id] = v;
  for (let again = true; again;) { again = false; const F = free.filter(k => !low.includes(k)), t = F.reduce((a, k) => a + S[k], 0) || 1; for (const k of F) if (S[k] * left / t < floor(k)) { low.push(k); left -= S[k] = floor(k); again = true; break; } if (!again) F.forEach(k => { S[k] *= left / t; }); }
  TD.held.push(id); TD.dirty = true;
}
function buildTime(){
  const r = tRx(); put($("#t-rx"), TM.receivers.map(q => `<button data-r="${esc(q.id)}" aria-pressed="${q.id === TRX}">${esc(q.name)}</button>`).join("")); $("#t-rx").hidden = TM.receivers.length < 2;
  if (!r) { $("#t-jobs").innerHTML = `<div class="none"><b>Nothing to divide yet</b><p>A receiver shows up here once it has scanned for a moment. After an update, that takes about a minute.</p></div>`; $("#t-state").textContent = ""; $("#t-stack").innerHTML = ""; $("#t-bandbox").hidden = true; ["auto", "undo", "save"].forEach(k => { $("#t-" + k).hidden = true; }); return; }
  $("#t-jobs").innerHTML = r.jobs.map((q, i) => `<div class="tj" data-j="${esc(q.id)}" style="--cc:${tColor(q, i)}"><i class="sw"></i>
      <div class="tn"><b>${esc(q.title)}</b><small>${esc(q.about || "")}</small></div>
      <div class="ts"><input type="range" min="0" max="100" step="1" aria-label="Share of ${esc(q.title)}"><label><input type="number" min="0" max="100" step="any" inputmode="decimal" aria-label="Percent for ${esc(q.title)}">%</label><button class="ibtn tp" aria-label="Keep this share">${icon("pin")}</button></div>
      <div class="te"><span class="tw"></span>${q.adjustable ? `<label>Turn <select aria-label="Length of a turn">${[...new Set([3, 4, 5, 8, 10, 12, 15, 20, 30, q.turn_s])].sort((a, b) => a - b).map(s => `<option value="${s}">${s} s</option>`).join("")}</select></label>` : ""}<small class="tu"></small></div></div>`).join("");
  $("#t-bandbox").hidden = r.bands.length < 2;
  $("#t-bands").innerHTML = r.bands.map(b => `<label class="tb"><span>${esc(b.title)}</span><select data-b="${esc(b.id)}">${[...new Set([...TM.every, b.every])].sort((x, y) => x - y).map(n => `<option value="${n}">${n === 0 ? "never" : n === 1 ? "every round" : n === 2 ? "every 2nd round" : n === 3 ? "every 3rd round" : `every ${n}th round`}</option>`).join("")}</select></label>`).join("");
  paintTime();
}
function paintTime(){
  const r = tRx(); if (!r || !TD) return; const S = TD.share, used = r.on && !TD.dirty;
  const mins = r.measured_s >= 3300 ? "last hour" : r.measured_s >= 60 ? "last " + tEvery(r.measured_s) : "";
  put($("#t-state"), (r.on ? `<b>Divided by you.</b> ` : `<b>Automatic:</b> each job runs by a clock of its own${r.set_before ? "" : ", and nothing guarantees it a turn"}. The numbers start from how it goes now. `) +
    (TD.dirty ? "" : r.on ? "The shares hold after a restart. " : "Move a slider to divide the time yourself. ") + (r.extra.length ? `Besides these, in the ${mins || "last minutes"}: ${r.extra.map(e => `${esc(e.title.toLowerCase())} ${tPct(e.pct)}%`).join(", ")}.` : "What you listen to or record yourself always goes first."));
  put($("#t-stack"), r.jobs.map((q, i) => S[q.id] > 0 ? `<i style="width:${S[q.id]}%;background:${tColor(q, i)}" title="${esc(q.title)} ${tPct(S[q.id])}%"></i>` : "").join(""));
  $$("#t-jobs .tj").forEach(el => {
    const q = r.jobs.find(x => x.id === el.dataset.j); if (!q) return; const v = S[q.id], [range, num] = el.querySelectorAll("input"), sel = el.querySelector("select"), pin = el.querySelector(".tp"), turn = !TD.turnSet[q.id] && q.typical_s || TD.turn[q.id];
    range.value = v; if (document.activeElement !== num) num.value = tPct(v); if (sel && document.activeElement !== sel) sel.value = TD.turn[q.id];
    const held = TD.held.includes(q.id); pin.setAttribute("aria-pressed", held); pin.title = held ? "Stays as you set it while you move others. Click to let it move." : "Keep this share while you move others"; el.classList.toggle("off", v < .05);
    const u = q.used, rd = r.round;
    el.querySelector(".tw").textContent = v < .05 ? "Off" : q.kind === "sweep" ? "" : !q.ready ? "Can't run now, its time goes to the others" : `${tEvery(turn)} about every ${tEvery(turn / v * 100)}${q.boosts ? ", more after a flash" : ""}`;
    el.querySelector(".tu").textContent = !mins ? "Measuring…" : q.kind === "sweep" ? `${mins}: ${u ? tPct(u.pct) : 0}%${rd && rd.every_s ? `, a round every ${tEvery(rd.every_s)}` : ""}` : u ? `${mins}: ${tPct(u.pct)}%, every ${tEvery(u.every_s)}, longest wait ${tEvery(u.longest_s)}` : `${mins}: no turn`;
  });
  $$("#t-bands select").forEach(s => { if (document.activeElement !== s) s.value = TD.every[s.dataset.b]; });
  $("#t-save").hidden = $("#t-undo").hidden = !TD.dirty; $("#t-auto").hidden = !r.on; $("#t-save").textContent = r.on ? "Save" : "Use these shares";
}
async function saveTime(body, said){
  const b = [$("#t-save"), $("#t-auto")]; b.forEach(x => { x.disabled = true; }); tMsg("Saving…");
  try { TM = await postJSON("/api/time", {rx: TRX, ...body}); tDraft(); buildTime(); tMsg(said); } catch(e) { tMsg("Couldn't save: " + e.message, true); }
  b.forEach(x => { x.disabled = false; });
}
$("#timebtn").onclick = () => openTime();
$("#t-rx").addEventListener("click", e => { const b = e.target.closest("[data-r]"); if (!b || b.dataset.r === TRX) return; if (TD && TD.dirty && !armed(b, "Drop changes?")) return; TRX = b.dataset.r; store.set("timeRx", TRX); tMsg(""); tDraft(); $("#t-rx")._html = null; buildTime(); });
$("#t-jobs").addEventListener("input", e => { if (e.target.type !== "range") return; tSet(e.target.closest(".tj").dataset.j, +e.target.value); tMsg("Not saved yet"); paintTime(); });
$("#t-jobs").addEventListener("change", e => {
  const id = e.target.closest(".tj").dataset.j; if (e.target.type === "number") { const v = parseFloat(e.target.value); e.target.blur(); if (isFinite(v)) tSet(id, v); }
  else if (e.target.tagName === "SELECT") { TD.turn[id] = +e.target.value; TD.turnSet[id] = 1; TD.dirty = true; e.target.blur(); } else return;
  tMsg(TD.dirty ? "Not saved yet" : ""); paintTime();
});
$("#t-jobs").addEventListener("click", e => { const p = e.target.closest(".tp"); if (!p) return; const id = p.closest(".tj").dataset.j; TD.held = TD.held.includes(id) ? TD.held.filter(k => k !== id) : [...TD.held, id]; paintTime(); });
$("#t-bands").addEventListener("change", e => { const s = e.target, b = s.dataset.b; TD.every[b] = +s.value; TD.everySet[b] = 1; TD.dirty = true; s.blur(); tMsg("Not saved yet"); paintTime(); });
$("#t-undo").onclick = () => { tDraft(); tMsg(""); buildTime(); };
$("#t-auto").onclick = e => { if (armed(e.target, "Really go back?")) saveTime({on: false}, "Back to automatic. Your shares are kept for next time."); };
$("#t-save").onclick = () => {
  const r = tRx(), pick = (all, set) => ({...Object.fromEntries(r[all === "every" ? "bands" : "jobs"].filter(q => q.own).map(q => [q.id, all === "every" ? q.every : q.turn_s])), ...Object.fromEntries(Object.keys(set).map(k => [k, TD[all][k]]))});
  saveTime({shares: TD.share, turns: pick("turn", TD.turnSet), every: pick("every", TD.everySet)}, "Saved. The receiver follows this from its next turn.");
};
every(() => { if ($("#timedlg").open) loadTime().catch(() => {}); }, 10000);
