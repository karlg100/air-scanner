"""Offline look at a raw FM recording (.cu8): is it gap-free, how strong are its stations, and what do the RDS decoders make of them?

  python3 tools/fm_check.py FILE.cu8 2400000 89.0 65536 89.7 [more channels in MHz]

The numbers: sample rate, centre in MHz, block length the recording was made with (the pilot's phase is compared from block to
block: jumps mean lost samples)."""
import sys, os, json, numpy as np
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import rds
path, fs, fc, chunk = sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]); chs = [float(x) for x in sys.argv[5:]]
raw = np.memmap(path, np.uint8, "r"); n = len(raw) // 2; print("samples", n, "seconds at fs %.2f" % (n / fs))
j = path[:-4] + ".json"
if os.path.exists(j):
    m = json.load(open(j)); print("wall clock %.2f s" % (m.get("ended", 0) - m.get("started", 0)))
s = raw[:2 * int(fs)].astype(np.float32) - 127.5; print("rms %.1f clipped %.5f" % (s.std(), np.mean((raw[:2 * int(fs)] < 2) | (raw[:2 * int(fs)] > 253))))
FS = 240000; C = rds.Channelizer(fs, {c: ((c - fc) * 1e6, FS, 70e3, 15e3) for c in chs}); D = {c: rds.Discriminator(FS) for c in chs}; M = {c: [] for c in chs}; P = {c: [] for c in chs}
B = 2 * int(fs * 0.25)
for i in range(0, 2 * n, B):
    x = (np.array(raw[i:i + B], np.float32) - 127.5).view(np.complex64)
    for c, z in C.feed(x).items():
        if len(z): M[c].append(D[c](z)); P[c].append(np.mean(np.abs(z) ** 2))
for c in chs:
    m = np.concatenate(M.pop(c)); print(f"\n== {c} MHz: {len(m) / FS:.1f} s, power {10 * np.log10(np.mean(P[c])):.1f} dB, deviation rms {m.std():.2f}")
    print(" pilot dB per second:", " ".join("%.0f" % rds.pilot_db(m[k:k + FS], FS) for k in range(0, len(m) - FS + 1, FS)))
    for lo, name, w in ((19000, "19 kHz", 400),):
        for T in (1, 4, 12):
            o = []
            for k in list(range(0, len(m) - T * FS + 1, T * FS))[:4]:
                v = m[k:k + T * FS]; F = np.abs(np.fft.rfft(v * np.hanning(len(v)))) ** 2; b = np.arange(int((lo - w) * T), int((lo + w) * T)); q = F[b]; t = np.argsort(q)[::-1][:3]
                o.append(" ".join("%+.2f Hz %.0f dB" % (b[u] / T - lo, 10 * np.log10(q[u] / np.median(q))) for u in t))
            print(f" {name} strongest lines, {T} s:", " | ".join(o))
    # phase of the pilot in steps of one USB block: jumps mean lost samples
    st = chunk / fs * FS; K = int(len(m) / st); t = np.arange(len(m)); y = m * np.exp(-2j * np.pi * ((19000 / FS * t) % 1)); cs = np.r_[0, np.cumsum(y)]
    e = (np.arange(K + 1) * st).astype(int); a = cs[e[1:]] - cs[e[:-1]]; d = np.angle(a[1:] * np.conj(a[:-1])) * 180 / np.pi
    print(" pilot phase step per block, degrees: median %.1f, |step| quartiles %s" % (np.median(d), np.round(np.percentile(np.abs(d), [25, 50, 75, 90]), 0)), "first 40:", np.round(d[:40]).astype(int).tolist())
    # RDS there at all? The spectrum around 57 kHz (it's two humps at +-1.2 kHz with a gap in the middle)
    v = m[:len(m) // 4096 * 4096].reshape(-1, 4096); F = (np.abs(np.fft.rfft(v * np.hanning(4096), axis=1)) ** 2).mean(0); f = np.arange(2049) * FS / 4096
    lev = lambda a, b: 10 * np.log10(F[(f >= a) & (f < b)].mean())
    ref = np.mean([lev(50e3, 53e3), lev(61e3, 64e3)]); print(" around 57 kHz against the noise at 50-53 and 61-64 kHz:", " ".join("%.1f:%.1f" % (g / 1e3, lev(g, g + 400) - ref) for g in np.arange(53.8e3, 60.2e3, 400)))
    # the squared 57 kHz subcarrier has lines at +-1187.5 Hz x 2 whatever the data: strength and exact place tell the bit clock
    u = m * np.exp(-2j * np.pi * ((57000 / FS * t) % 1)); k = len(u) // 40; w = np.convolve(u, np.hanning(161) / 80, "same")[:k * 40:40]; q = w ** 2
    for T in (2, 12):
        o = []
        for p in list(range(0, len(q) - T * 6000 + 1, T * 6000))[:4]:
            Q = np.abs(np.fft.fft(q[p:p + T * 6000] * np.hanning(T * 6000))) ** 2; g = np.fft.fftfreq(T * 6000, 1 / 6000); r = []
            for at in (0, -1187.5, 1187.5):
                s_ = np.abs(g - at) < 8; z = np.median(Q[np.abs(g - at) < 200]); i_ = np.argmax(Q * s_); r.append("%+.0f%+.2f Hz %.0f dB" % (at, g[i_] - at, 10 * np.log10(Q[i_] / z)))
            o.append(" ".join(r))
        print(f" squared subcarrier, {T} s:", " | ".join(o))
    # the weak reader on pieces of different lengths
    for T in (3, 6, 12, 24):
        W = rds.Weak(); o = []; got = []
        for k in range(0, len(m) - T * FS + 1, T * FS):
            b = W.s.copy(); W.feed(m[k:k + T * FS], FS); g = W.s - b; i_ = int(np.argmax(g)); got.append(f"{i_:04X}:{g[i_]:.1f}")
        if W.n: a = np.argsort(W.s)[::-1][:3]; print(f" weak reader, {T} s pieces:", " ".join(got), "| sum:", " ".join(f"{x:04X} {rds.callsign(int(x))} {W.s[x]:.1f}" for x in a), "| pi", W.pi and f"{W.pi:04X}")
        if W.pi is not None and T == 12:
            Q = rds.Repeats(W.pi)
            for k in range(0, len(m) - T * FS + 1, T * FS): Q.feed(rds.soft_bits(m[k:k + T * FS], FS)); print(f"   repeats, {k // FS + T} s: names {Q.names}, text {Q.text!r}, {rds.PTY_US[Q.pty or 0]!r}, {100 * Q.prior.reshape(32, 32).sum(1).max():.0f}% of the most frequent group")
            Q = rds.Repeats(W.pi).feed(rds.soft_bits(m, FS)); print(f"   repeats, all at once: names {Q.names}, text {Q.text!r}"); print("   texts, all at once:", [Q._read(e) for e in Q.texts])
    R = rds.Receiver(FS); b, _ = R.bits.feed(m); g = R.groups.feed(b); R.station.feed(g); print(" ordinary RDS:", R.station.fields(), "blocks", R.groups.ok, "/", R.groups.blocks, "quality %.2f" % R.bits.q)
