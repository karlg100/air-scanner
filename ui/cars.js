// Cars by their tire sensors (cars.py): the ones heard in the time shown, or every one there ever was, with names and a log of visits.
let CARS = null, CARS_ALL = false, CARS_AT = 0;
async function loadCars(){ CARS_AT = Date.now(); try { CARS = await j("/api/cars"); } catch(e) { return; } renderDecoded(); }
const carList = L => CARS_ALL && CARS ? CARS.items.filter(e => !DQ.q.trim() || [e.title, e.line, ...Object.values(e.fields)].join(" ").toLowerCase().includes(DQ.q.trim().toLowerCase())) : L;
const carItem = id => (DEC ? DEC.items : []).concat(CARS ? CARS.items : []).find(e => e.kind === "car" && e.id === id);
DEC_LIST.car = L => decCards(carList(L));
DEC_VIEW.car = (el, items) => {                              // how much was listened, without which the counts say little
  if (Date.now() - CARS_AT > 60000) loadCars();
  if (!CARS || !CARS.cars) { el.hidden = true; return; }
  el.hidden = false; const h = CARS.listened_h, more = CARS.cars > items.length;
  put(el, `<p class="sub">Which tires belong together is a guess. The counts are times heard: most cars pass without being read. Time spent listening for them: ${fmtS(h.today * 3600)} today, ${fmtS(h.week * 3600)} in 7 days, ${fmtS(h.month * 3600)} in 30 days, ${fmtS(h.year * 3600)} in 12 months (counted since ${tstr(CARS.since)}).</p>${more || CARS_ALL ? `<button class="btn sm" data-carall>${CARS_ALL ? "Show only the time chosen above" : `Show all ${CARS.cars} cars ever heard`}</button>` : ""}`);
};
$("#d-body").addEventListener("click", async e => {
  if (e.target.closest("[data-carall]")) { CARS_ALL = !CARS_ALL; const S = $('#d-body section[data-k="car"] .dlist'); if (S) S._html = null; return renderDecoded(); }
  const n = e.target.closest("[data-carname]"), f = e.target.closest("[data-carforget]"); if (!n && !f) return;
  const id = (n || f).dataset.carname || (n || f).dataset.carforget, c = carItem(id); if (!c) return;
  let body;
  if (n) { const v = prompt("A name for this car (empty for none):", c.data.named ? c.title : ""); if (v == null) return; body = {id, name: v}; }
  else { if (!confirm(`Delete the log of ${c.title}? This can't be undone. If it's heard again, it starts as a new car.`)) return; body = {id, forget: true}; }
  try { await postJSON("/api/cars", body); } catch(err) { alert("That didn't work: " + err.message); return; }
  await loadCars(); loadDecoded();
});
