// How well an antenna hears at a frequency, as dB below its best. The same estimate as antennas.py, so the curves here
// and the "antenna good / usable / poor" labels from the server agree (tests/test_ui.py checks both against each other).
const AntModel = (() => {
  const FLOOR = -30, DETUNE = 0.12;
  const quarterCm = mhz => 7495 / mhz;                       // a quarter wave in cm (each dipole arm, or a whip)
  function tunedDb(cm, mhz){
    const f0 = quarterCm(1) / cm, k0 = 2 * Math.floor(mhz / f0 / 2) + 1;
    return Math.max(...[Math.max(1, k0 - 2), k0, k0 + 2].map(k => -10 * Math.log10(1 + ((mhz / (k * f0) - 1) / DETUNE) ** 2) - (k - 1) / 2));
  }
  function fixedDb(p, mhz){
    if (p.good.some(([a, b]) => a <= mhz && mhz <= b)) return 0;
    let best = FLOOR;
    for (const [a, b] of p.usable) if (a <= mhz && mhz <= b) {      // -2 dB where it meets a good range, -10 dB at the far end
      const g = p.good.filter(r => Math.abs(r[0] - b) < 1e-6 || Math.abs(r[1] - a) < 1e-6);
      const up = g.some(r => Math.abs(r[0] - b) < 1e-6), down = g.some(r => Math.abs(r[1] - a) < 1e-6);
      const t = Math.log(mhz / a) / Math.log(b / a);
      best = Math.max(best, up && down ? -2 - 4 * Math.sin(Math.PI * t) : up ? -10 + 8 * t : down ? -2 - 8 * t : -6);
    }
    if (best > FLOOR) return best;
    for (const [a, b] of [...p.good, ...p.usable]) best = Math.max(best, -10 - 24 * Math.abs(Math.log2(mhz < a ? a / mhz : mhz / b)));
    return Math.max(FLOOR, best);
  }
  // cm: the length an adjustable antenna is set to; without it, each frequency gets the best length the antenna reaches
  function db(p, mhz, cm){
    if (!p || p.kind === "unknown") return null;
    if (p.kind === "fixed") return fixedDb(p, mhz);
    if (cm) return Math.max(FLOOR, tunedDb(cm, mhz));
    const q = quarterCm(mhz);
    return Math.max(FLOOR, q >= p.min_cm && q <= p.max_cm ? 0 : 3 * q >= p.min_cm && 3 * q <= p.max_cm ? -4 : tunedDb(q > p.max_cm ? p.max_cm : p.min_cm, mhz));
  }
  const grade = v => v == null ? null : v >= -3 ? "good" : v >= -10 ? "usable" : "poor";
  const overlap = (lo, hi, rs) => rs.reduce((s, [a, b]) => s + Math.max(0, Math.min(hi, b) - Math.max(lo, a)), 0);
  // good / usable / poor for a whole band
  function fit(p, lo, hi, cm){
    if (!p || p.kind === "unknown") return null;
    const mid = (lo + hi) / 2;
    if (p.kind === "adjustable") {
      if (cm) return grade(tunedDb(cm, mid));
      const q = quarterCm(mid);
      if (q > p.max_cm * 1.5) return "poor";
      if (q > p.max_cm) return "usable";
      if (q < p.min_cm) return 3 * q <= p.max_cm && 3 * q >= p.min_cm ? "usable" : q < p.min_cm / 3 ? "poor" : "usable";
      return "good";
    }
    const w = Math.max(hi - lo, 1e-6), g = overlap(lo, hi, p.good) / w, u = overlap(lo, hi, p.usable) / w;
    return g >= 0.5 ? "good" : g + u >= 0.5 ? "usable" : "poor";
  }
  // the length to set for a band, or null when it can't be reached
  function lengthFor(p, lo, hi){
    if (!p || p.kind !== "adjustable") return null;
    const q = quarterCm((lo + hi) / 2);
    if (q >= p.min_cm && q <= p.max_cm) return q;
    return 3 * q >= p.min_cm && 3 * q <= p.max_cm ? 3 * q : q > p.max_cm ? p.max_cm : p.min_cm;
  }
  return {db, fit, grade, lengthFor, quarterCm, FLOOR};
})();
if (typeof module !== "undefined") module.exports = AntModel;
