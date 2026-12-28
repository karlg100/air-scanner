"""Recordings without gaps ("Record without gaps", POST /api/iq with gapfree=1).

An ESP32-C5 whose firmware has the REC command records for seconds on end and drops the silence itself: what arrives is the
stretches of signal, each with its position in the recording to the sample. So the times between bursts are exact, which a
row of separate snapshots can't give. This module merges the stretches, finds the bursts inside the selection, works out
which of them repeat and how regularly, and hands a sample of the stretches to iqanalyse for modulation and decoders.

A stretch is (first sample number, int8 array n x 2 of I and Q).
"""
import json, time
import numpy as np
import iqanalyse

MAX_LOOKED_AT = 40            # stretches the modulation analysis and the decoders get
MAX_PIECE = 65536             # samples of one stretch they get
MAX_LISTED = 400              # bursts listed in the result
REF_MS = 20                   # recorded with its silence, before the recording: the noise level and DC offset


def merge(frames):
    """Join stretches that touch."""
    out = []
    for at, iq in frames:
        if out and out[-1][0] + out[-1][2] == at: out[-1][1].append(iq); out[-1][2] += len(iq)
        else: out.append([at, [iq], len(iq)])
    return [(at, np.concatenate(p) if len(p) > 1 else p[0]) for at, p, _ in out]


def cplx(iq):
    return iq[:, 0].astype(np.float32) + 1j * iq[:, 1].astype(np.float32)


def dc_of(stretches, first):
    """The DC offset (the LO's leakage) in each stretch. It wanders by about as much as the noise all the time, so `first`,
    from before the recording, isn't enough: what isn't removed looks like weak bursts at the tuned frequency. A stretch begins with 128
    samples of quiet that the board keeps before a burst; the median over neighbours skips the ones that don't."""
    if len(stretches) < 9: return np.full(len(stretches), first, np.complex64)
    head = np.array([cplx(iq[:112]).mean() for _, iq in stretches]); n = 15
    p = np.concatenate([head[n:0:-1] if len(head) > n else np.repeat(head[:1], n), head, head[-2:-n - 2:-1] if len(head) > n + 1 else np.repeat(head[-1:], n)])
    w = np.lib.stride_tricks.sliding_window_view(p, 2 * n + 1)
    return (np.median(w.real, 1) + 1j * np.median(w.imag, 1)).astype(np.complex64)


def bursts_in(x, fs, fc, lo, hi, noise):
    """Bursts of the selection in one stretch: (first sample, length, level over the noise in dB, centre MHz). A strong burst's
    edges are taken at a quarter of its power, and the filter's ringing beside it isn't a burst."""
    y, ps, _ = iqanalyse.select(x, fs, fc, lo, hi)
    out = []
    for a, b in iqanalyse._segments(ps > noise * iqanalyse.BURST_X, max(8, int(fs * 2e-6)), int(fs * 4e-6)):
        on = np.flatnonzero(ps[a:b] > np.median(ps[a:b]) / 4); a, b = a + on[0], a + on[-1] + 1; z = y[a:b]
        if len(z) < 2: continue
        off = float(np.angle(np.vdot(z[:-1], z[1:]))) * fs / (2 * np.pi)
        out.append((int(a), int(b - a), round(10 * float(np.log10(np.mean(np.abs(z) ** 2) / noise)), 1), round((lo + hi) / 2 + off / 1e6, 3)))
    near = 40e-6 * fs
    return [p for p in out if not any(q[2] > p[2] + 10 and p[0] < q[0] + q[1] + near and q[0] < p[0] + p[1] + near for q in out)]


def kinds(bursts, fs):
    """Bursts alike in length, level and frequency, and how regularly each kind comes. bursts: (sample, length, dB, MHz), by time."""
    K = []
    for i, (at, n, db, mhz) in enumerate(bursts):
        dur = n / fs * 1e6
        for k in K:
            c = k["mean"]
            if abs(mhz - c[2]) < 0.2 and abs(dur - c[0]) < max(6.0, 0.12 * c[0]) and abs(db - c[1]) < 4: break
        else:
            if len(K) >= 64: continue
            k = dict(mean=[dur, db, mhz], idx=[]); K.append(k)
        k["idx"].append(i); m = min(len(k["idx"]), 50)
        k["mean"] = [c + (v - c) / m for c, v in zip(k["mean"], (dur, db, mhz))]
    out = []
    for k in K:
        t = np.array([bursts[i][0] for i in k["idx"]]) / fs * 1e3
        e = dict(center_mhz=round(k["mean"][2], 2), dur_us=round(k["mean"][0], 1), level_db=round(k["mean"][1], 1), count=len(t),
                 first_ms=round(float(t[0]), 3), idx=k["idx"])
        r = period(t)
        if r: e.update(every_ms=round(r[0], 4), on_time_pct=round(100 * r[1]), jitter_us=round(r[2] * 1e3, 1))
        out.append(e)
    return sorted(out, key=lambda e: -e["count"])


def period(t):
    """(period, share of the times that fit it, spread of those that fit) of the times t (ms); None if they aren't regular.
    A few missing or extra ones don't matter: every time is counted against the nearest multiple."""
    if len(t) < 6: return None
    d = np.diff(t); T = float(np.median(d))
    if T <= 0: return None
    tol = max(0.03, 0.02 * T)
    for _ in range(3):                                      # from one step to the next first, then a line through all of them
        k = np.round(d / T); ok = (k >= 1) & (np.abs(d - k * T) < tol * np.maximum(1, np.sqrt(k)))
        if ok.mean() < 0.6: return None
        T = float(d[ok].sum() / k[ok].sum())
    step = np.maximum(np.round(d / T), 0); n = np.concatenate([[0], np.cumsum(step)])
    good = np.ones(len(t), bool)
    for _ in range(3):
        T, t0 = np.polyfit(n[good], t[good], 1); r = t - (t0 + n * T); good = np.abs(r) < tol
        if good.sum() < 6: return None
    if good.mean() < 0.6 or T <= 0: return None
    return float(T), float(good.mean()), float(np.std(r[good]))


def analyse(stretches, ref, fs, fc, lo, hi, meta, info):
    """The result for the page and MCP: iqanalyse's, for a sample of the stretches, plus `recording`."""
    t0 = time.time()
    dc = complex(cplx(ref).mean()); _, ps, _ = iqanalyse.select(cplx(ref) - dc, fs, fc, lo, hi); noise = float(np.percentile(ps, 20))
    D = dc_of(stretches, dc)
    B, where = [], []             # where: (stretch, first sample of the piece to look at)
    for i, (at, iq) in enumerate(stretches):
        for a, n, db, mhz in bursts_in(cplx(iq) - D[i], fs, fc, lo, hi, noise): B.append((at + a, n, db, mhz)); where.append((i, a // (MAX_PIECE // 2) * (MAX_PIECE // 2)))
    full = info.get("full_from")                 # from here on bursts are cut up and missing: they'd pass for kinds of their own
    good = B if full is None else [b for b in B if b[0] + b[1] < full]
    K = kinds(good, fs)
    # two of every kind, then others evenly through the recording
    pick = {where[i] for k in K[:MAX_LOOKED_AT // 4] for i in k["idx"][:2]}
    rest = sorted(set(where) - pick)
    pick |= {rest[int(j)] for j in np.linspace(0, len(rest) - 1, min(len(rest), MAX_LOOKED_AT - len(pick)))} if rest else set()
    real = sorted(pick)
    caps = [dict(x=cplx(stretches[i][1][o:o + MAX_PIECE]), ts=meta["ts"] + (stretches[i][0] + o) / fs, noise=noise, dc=complex(D[i])) for i, o in real]
    res = iqanalyse.analyse(caps, fs, fc, lo, hi, meta)
    # the analysis numbered what it was given; the files hold every stretch
    for g in res["groups"]:
        for ex in g["examples"]: o = real[ex["cap"]][1]; ex["cap"] = real[ex["cap"]][0]; ex["start"] += o
    for v in res["decoded"].values():
        for p in v if isinstance(v, list) else []: p["cap"] = real[p["cap"]][0]
    for p in res["per_capture"]: p["i"] = real[p["i"]][0]
    if res.get("img_spectrogram"): res["img_spectrogram"]["cap"] = real[res["img_spectrogram"]["cap"]][0]
    for k in K: k.pop("idx")
    total = info["samples"]
    kept = int(sum(len(q) for _, q in stretches))
    res["recording"] = dict(
        seconds=round(total / fs, 3), heard_pct=round(100 * (1 - info["lost"] / max(total, 1)), 2), signal_kept_pct=min(99.9, round(100 * kept / (kept + info["lost"]), 1)) if info["lost"] else 100.0,
        complete_s=round((total if full is None else full) / fs, 3), squelch_db=info["squelch_db"], bits=info.get("bits", 8),
        stretches=len(stretches), looked_at=len(real), kept_samples=kept, ended=info["ended"],
        bursts=len(B), kinds=K[:12],
        times=dict(columns=["ms", "us long", "dB over noise", "MHz"], rows=[[round(at / fs * 1e3, 3), round(n / fs * 1e6, 1), db, mhz] for at, n, db, mhz in B[:MAX_LISTED]]))
    res.update(captures=len(stretches), active_captures=len({i for i, _ in where}), analyse_s=round(time.time() - t0, 1))
    return res


def write_sigmf(base, stretches, fs, fc, meta, info):
    """All stretches as SigMF ci8, one capture segment each; core:global_index is its place in the recording."""
    segs = []; pos = 0; full = info.get("full_from")
    how = "recorded without gaps" if not info["lost"] else f"recorded, {info['lost']} samples lost" + \
        (f", nearly all of them after the first {full / fs:.3f} s, when the receiver's memory was full" if full is not None else "")
    with open(base + ".sigmf-data", "wb") as f:
        for at, iq in stretches:
            f.write(iq.tobytes()); ts = meta["ts"] + at / fs
            segs.append({"core:sample_start": pos, "core:global_index": int(at), "core:frequency": fc * 1e6,
                         "core:datetime": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ts)) + f".{int(ts % 1 * 1e6):06d}Z"})
            pos += len(iq)
    m = {"global": {"core:datatype": "ci8", "core:sample_rate": fs, "core:version": "1.0.0", "core:hw": meta.get("hw", "ESP-SDR"),
                    "core:recorder": "ESP Air Scanner",
                    "core:description": f"{meta.get('lo')}-{meta.get('hi')} MHz, {info['samples'] / fs:.3f} s {how}; silence left out "
                                        f"({len(stretches)} stretches at least {info['squelch_db']:g} dB over the noise; core:global_index is a stretch's "
                                        f"first sample in the recording)" if info["squelch_db"] else
                                        f"{meta.get('lo')}-{meta.get('hi')} MHz, {info['samples'] / fs:.3f} s {how}",
                    "airscan:gain": meta.get("gain"), "airscan:analog_bw_mhz": meta.get("bw"), "airscan:samples_lost": info["lost"], "airscan:recorded_bits": info.get("bits", 8)},
         "captures": segs, "annotations": []}
    with open(base + ".sigmf-meta", "w") as f: json.dump(m, f)
    return pos
