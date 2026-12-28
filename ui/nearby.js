// Bluetooth and Zigbee: one list from the Pi's Bluetooth chip, the raw signal and the ESP32-C5's own 802.15.4 radio (nearby.py),
// in four groups. Phones and trackers that change their address come last, folded up, as there are many of them.
const NEAR_G = [["zigbee", "Zigbee and Thread"], ["link", "Connections and classic Bluetooth"], ["device", "Devices with a name or fixed address"], ["passing", "Phones, trackers and others that change their address"]];
const NEAR_OPEN = new Set(store.json("nearopen", ["zigbee", "link", "device"])), NEAR_MAX = 30, NEAR_ALL = new Set();
DEC_LIST.nearby = L => NEAR_G.map(([g, label]) => {
  const M = L.filter(e => e.data.group === g), open = NEAR_OPEN.has(g) || !!DQ.q.trim(); if (!M.length) return "";
  const S = decSort(M), n = NEAR_ALL.has(g) ? S.length : NEAR_MAX;
  return `<h3 class="ngrp"><button data-ngrp="${g}" aria-expanded="${open}">${label} <small>${M.length}</small></button></h3>` + (open ? decCards(S.slice(0, n)) + (S.length > n ? `<button class="btn sm" data-nall="${g}">Show all ${S.length}</button>` : "") : "");
}).join("");
DEC_VIEW.nearby = (el, items) => {
  const has = h => items.filter(e => e.data.heard.includes(h)).length, both = items.filter(e => e.data.heard.includes("chip") && e.data.heard.includes("raw")).length;
  put(el, `<p class="sub">${has("chip")} heard by the Pi's Bluetooth chip, ${has("raw")} in the raw signal, ${both} by both${has("radio") ? `, ${has("radio")} by the 802.15.4 radio` : ""}. Contents of connections and Zigbee messages aren't read.</p>`);
};
$("#d-body").addEventListener("click", e => {
  const g = e.target.closest("[data-ngrp]"), a = e.target.closest("[data-nall]"); if (!g && !a) return;
  if (a) NEAR_ALL.add(a.dataset.nall); else { const k = g.dataset.ngrp; if (!NEAR_OPEN.delete(k)) NEAR_OPEN.add(k); store.set("nearopen", JSON.stringify([...NEAR_OPEN])); }
  renderDecoded();
});
