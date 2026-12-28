// The antenna dialog: pick what is plugged into each receiver, see where it hears well and which bands it suits.
// Looking at another antenna only previews it; "Use this antenna" saves it on the scanner.
let AR = null, AP = null, ACM = null, ABAND = null;          // receiver, previewed antenna, previewed length (cm), band pointed at
const aRx = () => rxList().find(r => r.id === AR);
function antButton(){ const r = rxFor(BAND) || rxList().find(r => r.antenna === "unknown") || rxList()[0]; $("#ant-now").textContent = r ? r.antenna === "unknown" ? "Set antenna" : shortAnt(r.antenna_label) : "Antenna"; $("#antbtn").title = r ? `Antenna on the ${r.name}` : "Antennas"; }
const rxFor = b => rxList().find(r => r.id === assignOf(b));
async function openAnt(rx){
  if (!BCAT) await loadCat().catch(() => {}); const L = rxList(); if (!L.length) return;
  AR = L.some(r => r.id === rx) ? rx : (rxFor(BAND) || L[0]).id; resetPreview(); if (!$("#antdlg").open) $("#antdlg").showModal(); $("#antdlg").focus(); renderAnt();
}
function resetPreview(){ const r = aRx(); AP = r.antenna; ACM = r.antenna_cm; ABAND = null; }
$("#antbtn").onclick = () => openAnt();

// Line drawings, one per antenna, all on a 64 x 72 box with the feed point low in the middle
const ANT_SVG = {
  unknown: `<circle cx="32" cy="36" r="17" stroke-dasharray="4 5"/><path d="M27 31a5 5 0 1 1 7 5c-1.600 1-2 1.800-2 4M32 46h.01"/>`,
  stock_whip: `<path d="M32 54V20"/><circle cx="32" cy="18" r="1.500"/><path d="M20 62h24l-4-8H24z"/>`,
  dipole: `<path d="M30 40L10 12M34 40l20-28"/><path d="M10 12l-3-4M54 12l3-4" stroke-dasharray="2 3"/><rect x="27" y="39" width="10" height="6" rx="2"/><path d="M32 45v21"/>`,
  vdipole: `<path d="M30 42L5 28M34 42l25-14"/><path d="M20 24a22 22 0 0124 0" stroke-dasharray="2 3"/><rect x="27" y="40" width="10" height="6" rx="2"/><path d="M32 46v20"/>`,
  telescopic: `<path d="M32 58V38" stroke-width="4"/><path d="M32 38V20" stroke-width="2.600"/><path d="M32 20V6" stroke-width="1.400"/><path d="M24 58h16v6H24z"/>`,
  discone: `<path d="M16 20h32M32 20v6"/><path d="M32 26L14 60M32 26l18 34M32 26l-9 34M32 26l9 34M32 26v34"/>`,
  vhf: `<path d="M32 60V6"/><path d="M32 60L16 68M32 60l16 8"/>`,
  dualband: `<path d="M32 62V38M32 30V8"/><path d="M28 38c0-2 8-2 8-4s-8-2-8-4"/><path d="M25 62h14v5H25z"/>`,
  uhf433: `<path d="M32 56V26" stroke-width="4"/><path d="M27 56h10v8H27z"/>`,
  cellular: `<path d="M27 8h10v34H27z"/><path d="M32 42v8" stroke-width="5"/><path d="M22 58h20v-6H22z"/>`,
  uhf915: `<path d="M32 56V38" stroke-width="5"/><path d="M27 56h10v8H27z"/>`,
  adsb: `<rect x="28" y="8" width="8" height="46" rx="4"/><path d="M32 14v6M32 25v6M32 36v6M32 54v12"/>`,
  gps: `<rect x="14" y="26" width="36" height="24" rx="5"/><rect x="22" y="32" width="20" height="12" rx="2"/><path d="M50 40h8"/>`,
  hfloop: `<circle cx="32" cy="28" r="21"/><rect x="26" y="47" width="12" height="7" rx="2"/><path d="M32 54v14"/>`,
  longwire: `<path d="M6 18q26 9 52 0"/><path d="M6 10v54M58 10v54M10 20v30h14"/><rect x="24" y="46" width="10" height="8" rx="2"/>`,
  wifi: `<path d="M22 62V22M42 62V22" stroke-width="4"/><path d="M14 62h36v5H14z"/>`,
};
const antPic = v => `<svg class="antpic" viewBox="0 0 64 72" aria-hidden="true">${ANT_SVG[v] || ANT_SVG.stock_whip}</svg>`;
const bestText = p => p.kind === "unknown" ? "" : p.kind === "adjustable" ? `Best ${fmtMHz(+(AntModel.quarterCm(p.max_cm)).toPrecision(2)).replace(" MHz", "")}–${fmtMHz(+(AntModel.quarterCm(p.min_cm)).toPrecision(2))}, set by its length` : "Best " + p.good.map(([a, b]) => fmtRange(a, b)).join(", ");
const myBands = r => BCAT.bands.filter(b => b.assigned === r.id && !isSurvey(b)).sort((a, b) => a.lo - b.lo);
const suits = (p, r) => myBands(r).filter(b => AntModel.fit(p, b.lo, b.hi) === "good").length;

function renderAnt(){
  const r = aRx(); if (!r) return;
  const p = antProfile(AP), adj = p.kind === "adjustable", mine = myBands(r);
  put($("#a-rx"), rxList().map(x => `<button data-rx="${x.id}" aria-pressed="${x.id === AR}"><i class="stdot ${rxState(x)[0] || "ok"}"></i>${esc(x.name)}</button>`).join("")); $("#antdlg-t").textContent = rxList().length > 1 ? "Antenna on" : `Antenna on the ${r.name}`; $("#a-rx").hidden = rxList().length < 2;
  drawAnt();
  const len = $("#alen"); len.hidden = !adj;
  if (adj) {
    const cm = ACM || 0, f = cm ? AntModel.quarterCm(cm) : 0;
    if (!$("#a-cm") || len.dataset.p !== AP) { len.dataset.p = AP; len.innerHTML = `<label>Length of ${esc(p.part)}<input type="range" id="a-cm" min="${p.min_cm}" max="${p.max_cm}" step="0.5"></label><output id="a-out"></output><button class="btn sm" id="a-auto">Best for each band</button>`; }
    if (document.activeElement !== $("#a-cm") || !cm) $("#a-cm").value = cm || AntModel.lengthFor(p, ...(mine[0] ? [mine[0].lo, mine[0].hi] : [144, 148])); $("#a-auto").setAttribute("aria-pressed", !cm);
    put($("#a-out"), cm ? `<b>${+cm.toFixed(1)} cm</b> · best at ${fmtMHz(+f.toPrecision(3))}` : `<b>Not set.</b> Drag, or click a band to set it`);
  }
  const saved = AP === r.antenna && (ACM || null) === (r.antenna_cm || null), good = mine.filter(b => AntModel.fit(p, b.lo, b.hi, ACM) === "good"), bad = mine.filter(b => AntModel.fit(p, b.lo, b.hi, ACM) === "poor");
  put($("#acta"), `<div>${antPic(AP)}<div><b>${esc(p.kind === "unknown" ? "Not set" : p.label)}</b><p>${p.kind === "unknown" ? "Pick the antenna plugged into this receiver. It only changes what this page tells you, not how it scans." : `${bestText(p)}. ${mine.length ? `${ACM || !adj ? "Suits" : "Can be set for"} ${good.length} of the ${mine.length} band${mine.length > 1 ? "s" : ""} scanned here${bad.length ? `; poor for ${esc(bad.slice(0, 4).map(b => b.short).join(", "))}${bad.length > 4 ? " and more" : ""}` : ""}.` : ""}${p.note ? " " + esc(p.note[0].toUpperCase() + p.note.slice(1)) + "." : ""}`}</p></div></div>${saved ? `<span class="inuse">In use</span>` : `<span class="ab"><button class="btn" data-undo>Back to current</button><button class="btn go" data-use>${AP === r.antenna ? "Save length" : "Use this antenna"}</button></span>`}`);
  const A = BCAT.antennas.filter(a => a.kind !== "unknown"), best = Math.max(0, ...A.map(a => suits(a, r))), inR = a => r.ranges.some(([lo, hi]) => (a.kind === "adjustable" ? [[AntModel.quarterCm(a.max_cm), AntModel.quarterCm(a.min_cm)]] : a.good).some(([p, q]) => Math.min(hi, q) > Math.max(lo, p)));
  put($("#agal"), A.map(a => ({a, n: suits(a, r), ok: inR(a)})).sort((x, y) => y.ok - x.ok || y.n - x.n).map(({a, n, ok}) => `<button class="ac${a.value === AP ? " sel" : ""}${ok ? "" : " dim"}" data-a="${a.value}">${antPic(a.value)}<span><b>${esc(shortAnt(a.label))}</b><small>${ok ? bestText(a) : "Outside this receiver's range"}</small>${ok && mine.length ? `<small class="${n ? "g" : ""}">${n ? `${a.kind === "adjustable" ? "can suit" : "suits"} ${n} of ${mine.length}` : "suits none of its bands"}${n === best && n ? " · best match" : ""}</small>` : ""}</span>${a.value === r.antenna ? `<em>In use</em>` : ""}</button>`).join(""));
}
const AM = {w: 800, l: 34, r: 8, mr: [24, 1800]};
function drawAnt(){
  const box = $("#aplot"), r = aRx(), p = antProfile(AP), W = box.clientWidth; if (!W) return; AM.w = W;
  const lo = Math.min(...r.ranges.map(q => q[0])), hi = Math.max(...r.ranges.map(q => q[1])); AM.mr = [lo / 1.05, hi * 1.05];
  const x = f => AM.l + Math.log(f / AM.mr[0]) / Math.log(AM.mr[1] / AM.mr[0]) * (W - AM.l - AM.r), fo = q => AM.mr[0] * Math.exp((q - AM.l) / (W - AM.l - AM.r) * Math.log(AM.mr[1] / AM.mr[0])); AM.f = fo;
  const y0 = 10, h = 150, Y = v => y0 + h - (1 + v / 24) * h; let s = "";
  for (const [v, t] of [[0, "best"], [-3, ""], [-10, "−10"], [-20, "−20"]]) s += `<line class="gl${v === -3 || v === -10 ? " th" : ""}" x1="${AM.l}" x2="${W - AM.r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="tk" x="${AM.l - 5}" y="${Y(v) + 4}" text-anchor="end">${t}</text>`;
  for (const [a, b] of r.ranges) s += `<rect class="rin" x="${x(a)}" y="${y0}" width="${x(b) - x(a)}" height="${h}" rx="4"/>`;
  if (r.antenna !== "unknown" && AP !== r.antenna) { const sp = antProfile(r.antenna), pts = []; for (let q = AM.l; q <= W - AM.r; q += 3) { const f = fo(q); if (r.ranges.some(([a, b]) => a <= f && f <= b)) pts.push(`${q},${Y(Math.max(-23, AntModel.db(sp, f, r.antenna_cm))).toFixed(1)}`); } s += `<polyline class="old" points="${pts.join(" ")}"/>`; }
  s += curve(p, ACM, r.ranges, y0, h, x, fo, AM.l, W - AM.r); if (p.kind === "unknown") s += `<text class="tk big" x="${W / 2}" y="${y0 + h / 2 - 8}" text-anchor="middle">Choose an antenna below to see where it hears best</text>`;
  const bs = myBands(r), lanes = []; const top = y0 + h + 24;
  for (const f of logTicks(AM.mr[0], AM.mr[1], W - AM.l)) s += `<line class="gl" x1="${x(f)}" x2="${x(f)}" y1="${y0 + h}" y2="${y0 + h + 4}"/><text class="tk" x="${x(f)}" y="${y0 + h + 16}" text-anchor="middle">${mfmt(f)}</text>`;
  for (const b of bs) {
    const xa = x(Math.max(b.lo, AM.mr[0])), w = Math.max(6, x(Math.min(b.hi, AM.mr[1])) - xa), tw = textW(b.short), inn = w > tw + 8, left = !inn && xa + w + tw + 8 > W, ext = inn ? [xa, xa + w] : left ? [xa - tw - 7, xa + w] : [xa, xa + w + tw + 7];
    let i = lanes.findIndex(l => l.every(([p, q]) => ext[1] < p - 4 || ext[0] > q + 4)); if (i < 0) { i = lanes.length; lanes.push([]); } lanes[i].push(ext);
    const y = top + i * 22, ft = AntModel.fit(p, b.lo, b.hi, ACM), c = ft ? FIT_C[ft] : "#8a94a3"; s += `<g class="ab" data-ab="${b.id}"><title>${esc(b.label)}${ft ? ": " + FIT_T[ft] : ""}</title><rect class="hit" x="${ext[0]}" y="${y - 2}" width="${ext[1] - ext[0]}" height="21"/><rect x="${xa}" y="${y}" width="${w}" height="16" rx="${Math.min(5, w / 2.5)}" fill="${c}" fill-opacity="${b.id === ABAND ? 1 : .85}"/><text x="${inn ? xa + w / 2 : left ? xa - 5 : xa + w + 5}" y="${y + 12}" text-anchor="${inn ? "middle" : left ? "end" : "start"}"${inn ? ` style="fill:#fff"` : ""}>${esc(b.short)}</text></g>`;
  }
  const H = top + Math.max(1, lanes.length) * 22 + 2; s += `<line id="aguide" class="guide" y1="${y0}" y2="${y0 + h}" hidden/>`;
  box.innerHTML = `<svg viewBox="0 0 ${W} ${H}" height="${H}">${s}</svg><div class="atip" id="atip" hidden></div>`;
}
$("#aplot").addEventListener("pointermove", e => {
  const box = $("#aplot"), q = e.clientX - box.getBoundingClientRect().left, g = $("#aguide"), tip = $("#atip"); if (!g || !AM.f) return; const f = AM.f(q), r = aRx(), p = antProfile(AP), inside = r.ranges.some(([a, b]) => a <= f && f <= b), v = inside ? AntModel.db(p, f, ACM) : null;
  const ab = e.target.closest("[data-ab]"), b = ab && BCAT.bands.find(x => x.id === ab.dataset.ab), ft = b && AntModel.fit(p, b.lo, b.hi, ACM), cm = b && AntModel.lengthFor(p, b.lo, b.hi); g.toggleAttribute("hidden", q < AM.l || !!b); g.setAttribute("x1", q); g.setAttribute("x2", q);
  tip.hidden = q < AM.l; put(tip, b ? `<b>${esc(b.label)}</b> ${ft ? FIT_T[ft] : ""}${cm ? ` · ${esc(p.part)} at ${Math.round(cm)} cm; click to set` : ""}` : `<b>${fmtMHz(+f.toPrecision(3))}</b> ${v == null ? inside ? "" : "out of this receiver's reach" : v > -.5 ? "at its best" : `${Math.round(-v)} dB below its best`}`); tip.style.left = clamp(q + 12, 0, AM.w - tip.offsetWidth - 4) + "px";
});
$("#aplot").addEventListener("pointerleave", () => { const t = $("#atip"), g = $("#aguide"); if (t) t.hidden = true; if (g) g.setAttribute("hidden", ""); });
$("#aplot").addEventListener("click", e => { const g = e.target.closest("[data-ab]"), p = antProfile(AP); if (!g || p.kind !== "adjustable") return; const b = BCAT.bands.find(x => x.id === g.dataset.ab); ACM = +AntModel.lengthFor(p, b.lo, b.hi).toFixed(1); $("#a-cm").value = ACM; renderAnt(); });
$("#alen").addEventListener("input", e => { if (e.target.id === "a-cm") { ACM = +e.target.value; renderAnt(); } });
$("#alen").addEventListener("click", e => { if (e.target.closest("#a-auto")) { ACM = null; renderAnt(); } });
$("#a-rx").addEventListener("click", e => { const b = e.target.closest("button"); if (b) { AR = b.dataset.rx; resetPreview(); renderAnt(); } });
$("#agal").addEventListener("click", e => { const b = e.target.closest("[data-a]"); if (!b) return; const r = aRx(); AP = b.dataset.a; ACM = AP === r.antenna ? r.antenna_cm : null; renderAnt(); $("#antdlg").scrollTo({top: 0, behavior: "smooth"}); });
$("#acta").addEventListener("click", async e => {
  if (e.target.closest("[data-undo]")) { resetPreview(); return renderAnt(); } const u = e.target.closest("[data-use]"); if (!u) return; const r = aRx(); u.disabled = true; u.textContent = "Saving…";
  try { if (AP !== r.antenna) await postJSON("/api/hw/config", {device: AR, key: "antenna", value: AP}); if (antProfile(AP).kind === "adjustable") await postJSON("/api/hw/config", {device: AR, key: "antenna_cm", value: ACM || null}); await loadCat(); resetPreview(); renderAnt(); if ($("#banddlg").open) renderBands(true); renderAir(); }
  catch(err) { u.disabled = false; u.textContent = "Couldn't save: " + err.message; }
});
new ResizeObserver(() => { if ($("#antdlg").open) drawAnt(); }).observe($("#aplot"));
