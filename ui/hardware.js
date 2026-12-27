// The hardware dialog: receivers, the Pi's own radios, settings and actions, firmware flashing, AI access tokens; the
// quiet-radio switch; and the bars under the header that say when something needs attention.
let HW = null, HWOPEN = null, HWPOLL = 0;
const espSeen = () => store.json("espSeen", []);
async function refreshHw(force){
  try { HW = await j("/api/hw" + (force ? "?force=1" : "")); if (!TOK) await refreshTok(); renderHw(); } catch(e) { return; }
  // while a board is being identified or flashed, poll quickly so the progress bar moves
  clearTimeout(HWPOLL); if (HW.devices.some(d => d.job && (d.job.state === "identify" || d.job.state === "flash"))) HWPOLL = setTimeout(() => refreshHw(true), 1200);
  // a newly plugged-in ESP32: open its panel once (per browser) so it can be set up
  const fresh = HW.devices.find(d => d.prompt && !espSeen().includes(d.id));
  if (fresh && !anyDialog() && $("#evpop").hidden) { store.set("espSeen", JSON.stringify([...espSeen(), fresh.id].slice(-30))); openHw(fresh.id); }
}
function renderHw(){
  if (!HW) return; const live = HW.devices.filter(d => d.state !== "absent"), bad = live.filter(d => d.state === "bad" || d.state === "warn");
  $("#hwdot").className = "stdot " + (["bad", "warn"].find(s => live.some(d => d.state === s)) || "ok"); $("#hwbtn").title = bad.length ? bad.map(d => `${d.name}: ${d.summary}`).join(" · ") : "Receivers and hardware: all OK";
  if (!$("#hwdlg").open) return;
  if (!HWOPEN) HWOPEN = (bad[0] || HW.devices[0] || {}).id;
  put($("#hwbar"), HW.devices.map(d => `<button class="hwchip" data-id="${esc(d.id)}" aria-pressed="${HWOPEN === d.id}" title="${esc(d.summary)}"><i class="stdot ${d.enabled === false || d.state === "absent" || d.state === "off" ? "off" : d.state}"></i><span><b>${esc(d.name)}</b><small>${esc(d.enabled === false ? "turned off" : d.range_label || d.summary)}</small></span></button>`).join("") +
    `<button class="hwchip" data-id="mcp" aria-pressed="${HWOPEN === "mcp"}"><i class="stdot ${TOK && TOK.required ? "ok" : "off"}"></i><span><b>AI access</b><small>${TOK ? TOK.required ? TOK.tokens.length + " token" + (TOK.tokens.length > 1 ? "s" : "") : "open" : ""}</small></span></button>`);
  if (!$("#hwpop").contains(document.activeElement) || document.activeElement.tagName === "BUTTON") renderHwPop();
}
function openHw(id){ HWOPEN = id || null; TOKNEW = null; if (!$("#hwdlg").open) $("#hwdlg").showModal(); $("#hwdlg").focus(); renderHw(); refreshHw(true); }
$("#hwbtn").onclick = () => openHw();
$("#hwdlg").addEventListener("close", () => { TOKNEW = null; });
$("#hwbar").addEventListener("click", e => { const b = e.target.closest("[data-id]"); if (b) { HWOPEN = b.dataset.id; TOKNEW = null; $("#hwpop")._html = null; renderHw(); renderHwPop(); } });
$("#hwpop").addEventListener("click", async e => {
  const b = e.target.closest("[data-pow]"); if (!b) return; b.disabled = true;
  try { await postJSON("/api/hw/config", {device: b.dataset.pow, key: "enabled", value: b.getAttribute("aria-pressed") !== "true"}); } catch(err) { console.error(err); }
  b.blur(); await refreshHw(true); refreshLive(); loadCat().catch(() => {});
});

// ---- AI access: API tokens for the MCP endpoint ----
let TOK = null, TOKNEW = null;
async function refreshTok(){ try { TOK = await j("/api/tokens"); } catch(e) {} }
function renderTokPop(){
  const pop = $("#hwpop"), on = TOK && TOK.required, url = location.origin + "/mcp";
  pop.className = "hwpop st-" + (on ? "ok" : "off");
  pop.innerHTML = `<div class="hwph"><i></i><b>AI assistants · MCP endpoint</b></div>
    <div class="hwsum">${on ? "A token is required for " : "Open: anything on your network can use "}<code>${esc(url)}</code></div>
    ${TOKNEW ? `<div class="toknew"><b>New token “${esc(TOKNEW.name)}” (${TOKNEW.scope === "read" ? "read-only" : "full access"})</b>
        <div class="tokrow"><input readonly value="${esc(TOKNEW.token)}" id="toknewv"><button class="btn sm" data-copy>Copy</button></div>
        <div class="hwhelp">Copy it now: only a hash is kept, so it can't be shown again. Clients send it as <code>Authorization: Bearer …</code>, e.g.<br>
        <code>claude mcp add --transport http air-scanner ${esc(url)} --header "Authorization: Bearer ${esc(TOKNEW.token)}"</code></div></div>` : ""}
    ${TOK && TOK.tokens.length ? `<table class="toktab"><tr><td>Name</td><td>Access</td><td>Last used</td><td></td></tr>${TOK.tokens.map(t =>
      `<tr><td title="${esc(t.hint)} · made ${esc(new Date(t.created * 1000).toLocaleString())}">${esc(t.name)}</td><td>${t.scope === "read" ? "read-only" : "full"}</td>
       <td title="${esc(t.last_ip || "")}">${agoT(t.last_used)}</td><td><button class="btn sm" data-revoke="${t.id}" data-name="${esc(t.name)}">Revoke</button></td></tr>`).join("")}</table>` : ""}
    <h4>New token</h4>
    <div class="hwcfg tokform"><input id="tokname" maxlength="60" placeholder="Name, e.g. Claude on my laptop">
      <select id="tokscope"><option value="full">Full access</option><option value="read">Read-only</option></select>
      <button class="btn sm go" data-make>Create</button></div>
    <div class="hwhelp">${on ? "Revoke the last token and the endpoint is open again." : "Making the first token locks the endpoint: from then on every request needs one."}
      Read-only tokens see only the tools that don't change anything. Tokens protect the MCP endpoint only; this page itself has no login.
      Over SSH (stdio) no token is needed. See docs/mcp.md.</div>
    <div class="hwmsg" id="hwmsg"></div>`;
  const msg = t => { const m = $("#hwmsg"); if (m) m.textContent = t; };
  const cp = pop.querySelector("[data-copy]");
  if (cp) cp.onclick = async () => { const v = $("#toknewv"); v.select();
    try { await navigator.clipboard.writeText(v.value); msg("Copied"); } catch(e) { document.execCommand && document.execCommand("copy"); msg("Selected: press Ctrl/⌘-C if it didn't copy"); } };
  pop.querySelector("[data-make]").onclick = async e => {
    e.target.disabled = true; msg("Creating…");
    try { TOKNEW = await postJSON("/api/tokens", {name: $("#tokname").value, scope: $("#tokscope").value}); await refreshTok(); renderHw(); renderTokPop(); }
    catch(err) { msg("Couldn't create it: " + err.message); e.target.disabled = false; }
  };
  pop.querySelectorAll("[data-revoke]").forEach(b => b.onclick = async () => {
    const last = TOK.tokens.length === 1;
    if (!confirm(`Revoke “${b.dataset.name}”? Anything using it stops working${last ? ", and with no tokens left the endpoint is open to your whole network again" : ""}.`)) return;
    b.disabled = true;
    try { await postJSON("/api/tokens/revoke", {id: +b.dataset.revoke}); TOKNEW = null; await refreshTok(); renderHw(); renderTokPop(); }
    catch(err) { msg("Couldn't revoke it: " + err.message); b.disabled = false; }
  });
}
function renderHwPop(){
  if (HWOPEN === "mcp") return renderTokPop();
  const d = HW && HW.devices.find(x => x.id === HWOPEN); const pop = $("#hwpop");
  if (!d) { put(pop, ""); return; }
  pop.className = "hwpop st-" + d.state;
  pop.innerHTML = `<div class="hwph"><i></i><b>${esc(d.title)}</b>${d.enabled !== undefined ? `<button class="switch" role="switch" data-pow="${d.id}" aria-pressed="${d.enabled}" aria-checked="${d.enabled}" title="${d.enabled ? "Turn this receiver off: no sweeps, no warnings" : "Turn this receiver on"}"><i></i>${d.enabled ? "On" : "Off"}</button>` : ""}</div>
    <div class="hwsum">${esc(d.summary)}</div>
    <table>${d.details.map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("")}</table>
    ${d.config.length ? `<h4>Settings</h4>` + d.config.map(c => c.type === "pills"
      ? `<div class="hwcfg hwbands"><span>${esc(c.label)}</span><div class="bandpills">${c.options.filter(o => o.on).map(o => `<span class="bpill" aria-pressed="true" title="${esc((o.title || o.label) + " · " + (o.range || ""))}">${esc(o.label)}</span>`).join("") || `<span class="mutedc">none</span>`}
          <button class="btn sm go" data-openbands>Choose bands…</button> <button class="btn sm" data-opentime="${esc(d.id)}">Divide its time…</button></div><div class="hwhelp">Every band this receiver can hear, and your own ranges, are in the band dialog.${c.options.some(o => o.on && o.note) ? "<br>" + c.options.filter(o => o.on && o.note).map(o => esc(o.label + ": " + o.note)).join("<br>") : ""}</div></div>`
      : c.type === "select"
      ? `<div class="hwcfg"><label for="hwc-${c.key}">${esc(c.label)}</label><select id="hwc-${c.key}" data-cfgsel="${c.key}">${c.options.map(o => `<option value="${esc(o.value)}" ${o.value === c.value ? "selected" : ""}>${esc(o.label)}</option>`).join("")}</select><span></span><div class="hwhelp">${esc(c.help || "")}</div></div>`
      : c.type === "toggle"
      ? `<div class="hwcfg"><span>${esc(c.label)}</span><span></span><button class="pilltog" data-cfg="${c.key}" data-type="toggle" aria-pressed="${c.value}"><span class="dotmark"></span>${c.value ? "On" : "Off"}</button><div class="hwhelp">${esc(c.help || "")}</div></div>`
      : `<div class="hwcfg"><label for="hwc-${c.key}">${esc(c.label)}</label><input type="number" id="hwc-${c.key}" value="${c.value}" min="${c.min}" max="${c.max}" step="1"><button class="btn sm" data-cfg="${c.key}">Apply</button><div class="hwhelp">${esc(c.help || "")} (${c.min}–${c.max})</div></div>`).join("") : ""}
    ${d.job && d.job.state ? `<div class="hwjob ${d.job.state}">
        ${d.job.pct != null ? `<div class="bar100"><i style="width:${d.job.pct}%;background:${d.job.state === "error" ? "#dc2626" : "var(--accent)"}"></i></div>` : (d.job.state === "identify" || d.job.state === "flash") ? `<div class="bar100 busy"><i></i></div>` : ""}
        <div class="hwjobmsg">${esc(d.job.msg || "")}</div>
        ${(d.job.log || []).length ? `<pre class="hwlog">${esc(d.job.log.join("\n"))}</pre>` : ""}</div>` : ""}
    ${d.actions.length ? `<h4>Actions</h4><div class="hwacts">${d.actions.map(a => `<button class="btn sm${a.id === "flash" ? " go" : ""}" data-act="${a.id}" ${a.confirm ? `data-confirm="${esc(a.confirm)}"` : ""}>${esc(a.label)}</button>`).join("")}</div>` : ""}
    <div class="hwmsg" id="hwmsg"></div>`;
  const msg = t => { const m = $("#hwmsg"); if (m) m.textContent = t; };
  pop.querySelectorAll("[data-cfgsel]").forEach(sel => sel.onchange = async () => {
    sel.disabled = true; msg("Saving…");
    try { const r = await postJSON("/api/hw/config", {device: d.id, key: sel.dataset.cfgsel, value: sel.value}); msg(r.note ? "Saved · " + r.note : "Saved"); loadCat(); }
    catch(e) { msg("Couldn't save: " + e.message); }
    sel.disabled = false;
  });
  pop.querySelectorAll("[data-cfg]").forEach(b => b.onclick = async () => {
    const key = b.dataset.cfg, value = b.dataset.type === "toggle" ? b.getAttribute("aria-pressed") !== "true" : $("#hwc-" + key).value;
    b.disabled = true; msg("Saving…");
    try { const r = await postJSON("/api/hw/config", {device: d.id, key, value}); msg(r.note ? "Saved · " + r.note : "Saved"); }
    catch(e) { msg("Couldn't save: " + e.message); }
    b.disabled = false; document.activeElement && document.activeElement.blur(); setTimeout(() => refreshHw(true), 1500);
  });
  pop.querySelectorAll("[data-opentime]").forEach(b => b.onclick = () => { $("#hwdlg").close(); openTime(b.dataset.opentime); });
  pop.querySelectorAll("[data-openbands]").forEach(b => b.onclick = () => { $("#hwdlg").close(); openBands(); });
  pop.querySelectorAll("[data-act]").forEach(b => b.onclick = async () => {
    if (b.dataset.confirm && !b.dataset.armed) {               // destructive: tap twice
      b.dataset.armed = "1"; b.dataset.label = b.textContent; b.textContent = "Tap again to confirm"; msg(b.dataset.confirm);
      setTimeout(() => { if (b.isConnected && b.dataset.armed) { delete b.dataset.armed; b.textContent = b.dataset.label; msg(""); } }, 6000);
      return;
    }
    const label = b.dataset.label || b.textContent; b.disabled = true; b.textContent = "Working…"; msg("");
    try { const r = await postJSON("/api/hw/action", {device: d.id, action: b.dataset.act, confirm: b.dataset.armed ? 1 : 0});
      msg(r.started ? "Started…" : r.port_present === false ? "Done, but the device didn't reappear. Check the cable." : "Done."); }
    catch(e) { msg("Failed: " + e.message); }
    b.disabled = false; b.textContent = label; delete b.dataset.armed;
    setTimeout(() => { refreshHw(true); refreshLive(); }, d.id.startsWith("esp:") ? 600 : 2000);
  });
  pop.querySelectorAll("input").forEach(inp => inp.onkeydown = e => { if (e.key === "Enter") pop.querySelector(`[data-cfg="${inp.id.slice(4)}"]`).click(); });
}

// ---------- quiet the Pi's own radio ----------
let QUIET_END = +store.get("quietEnd", 0) || 0;
function showQuiet(){ const el = $("#qbanner"), left = QUIET_END - nowS(); el.hidden = left <= 0; if (left > 0) put(el, `<span>The Pi's Wi-Fi and Bluetooth are off until <b>${new Date(QUIET_END * 1000).toLocaleTimeString([], hm)}</b> (${Math.ceil(left / 60)} min). Recording continues; over Wi-Fi this page reconnects by itself.</span>`); }
$("#qbtn").onclick = async () => {
  const b = $("#qbtn"), m = +$("#qmin").value; if (!armed(b, `Off for ${m >= 60 ? m / 60 + " h" : m + " min"}?`)) return; b.disabled = true;
  try { const r = await postJSON(`/api/quiet?minutes=${m}`, {}); QUIET_END = r.end; store.set("quietEnd", String(r.end)); QUIET.push([r.start, r.end]); showQuiet(); drawOver(); $("#hwdlg").close(); }
  catch(e) { $("#qbanner").hidden = false; put($("#qbanner"), "Couldn't turn the radio off: " + esc(e.message)); } b.disabled = false;
};

// ---------- focus scan ----------
function renderFocus(){
  const sc = META.scan || {}, el = $("#focusbar"), B = bandOf("focus"), g = B && B.grid; el.hidden = sc.mode !== "focus"; if (el.hidden) return;
  put(el, `<span><b>Focus scan:</b> only ${(+sc.lo).toFixed(2)}–${(+sc.hi).toFixed(2)} MHz${g ? `, ${(g.step * 1000).toFixed(1)} kHz steps` : ""}. Other bands are paused.</span><button class="btn sm" id="fullscan">Back to all bands</button>`);
}
$("#focusbar").addEventListener("click", async e => { if (!e.target.closest("#fullscan")) return; e.target.disabled = true; try { await postJSON("/api/scan?mode=full", {}); await refreshLive(); } catch(err) { console.error(err); } e.target.disabled = false; });

// ---------- the ESP32 stopped delivering ----------
let SDRHID = null;                                           // the outage the viewer dismissed
function renderSdr(){
  const s = META.sdr || {}, el = $("#sdrbar"), now = nowS(), bad = ["disconnected", "error", "stalled"].includes(s.state), since = s.since || META.last_ts || now, key = s.state + Math.round(since); el.hidden = !bad || SDRHID === key; if (el.hidden) return;
  const P = s.power || {}, rec = s.recover, T0 = `since ${new Date(since * 1000).toLocaleTimeString([], hm)} (${fmtS(now - since)})`; el.dataset.key = key;
  const t = {disconnected: ["ESP32 unplugged", `Not seen on USB ${T0}. Reseat its cable at both ends or try another: some USB-C cables carry no data. It reconnects by itself.`], error: ["ESP32 not answering", `${T0[0].toUpperCase() + T0.slice(1)}. A power-cycle of the USB sockets usually clears this.`], stalled: ["Scanner stopped recording", `No sweeps ${T0}. The capture service may have hung (<code>sudo systemctl restart airscan-rx</code> on the Pi), or the ESP32 has.`]}[s.state];
  put(el, `<span><b>${t[0]}.</b> ${t[1]}${s.err ? ` <code>${esc(s.err)}</code>` : ""}${P.undervolt_now || P.undervolt_since_boot ? ` <b>The Pi ${P.undervolt_now ? "reports undervoltage right now" : "has reported undervoltage since it started"}</b>: a weak power supply can make USB devices drop out.` : ""}${rec && rec.ts ? ` Last USB power-cycle ${agoT(rec.ts)}${rec.ok ? s.state === "disconnected" ? "; it didn't come back, so suspect the cable." : "." : " failed: " + esc(rec.msg || "")}` : ""}</span><span class="ab"><button class="btn sm go" data-retry>Power-cycle USB</button><button class="btn sm" data-hide>Hide</button></span>`);
}
$("#sdrbar").addEventListener("click", async e => {
  if (e.target.closest("[data-hide]")) { SDRHID = $("#sdrbar").dataset.key; $("#sdrbar").hidden = true; } const b = e.target.closest("[data-retry]"); if (!b) return; b.disabled = true; b.textContent = "Power-cycling…";
  try { const r = await postJSON("/api/sdr/recover", {}); b.textContent = r.port_present ? "Back, reconnecting…" : "It didn't reappear"; } catch(err) { b.textContent = "Failed: " + err.message; } setTimeout(() => { $("#sdrbar")._html = null; refreshLive(); }, 4000);
});
