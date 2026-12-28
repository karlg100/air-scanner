"""Weather fax and SSTV decoding from synthetic audio (the tones a real transmission makes), including through the
SSB demodulator, plus the PNG writer."""
import json, os, zlib, struct
import numpy as np
import audio as A, imaging as I

FS = A.FS_AUDIO


def tones(freqs_durs, fs=FS):
    """Phase-continuous audio from [(freq_hz or array, seconds)] -> int16."""
    out = []; ph = 0.0
    for f, d in freqs_durs:
        n = int(round(d * fs)); fr = np.broadcast_to(np.asarray(f, float), (n,)) if np.ndim(f) == 0 else np.interp(np.linspace(0, len(f) - 1, n), np.arange(len(f)), f)
        p = ph + 2 * np.pi * np.cumsum(fr) / fs; ph = p[-1] if n else ph
        out.append(np.sin(p))
    return (np.concatenate(out) * 12000).astype(np.int16)


def read_png(path):
    b = open(path, "rb").read(); assert b[:8] == b"\x89PNG\r\n\x1a\n"
    w, h, depth, ctype = struct.unpack(">IIBB", b[16:26])
    i = 8; data = b""
    while i < len(b):
        n = struct.unpack(">I", b[i:i + 4])[0]; t = b[i + 4:i + 8]
        if t == b"IDAT": data += b[i + 8:i + 8 + n]
        i += 12 + n
    ch = 3 if ctype == 2 else 1
    raw = np.frombuffer(zlib.decompress(data), np.uint8).reshape(h, 1 + w * ch)[:, 1:]
    return raw.reshape(h, w, ch) if ch == 3 else raw.reshape(h, w)


def feed(dec, pcm, chunk=4096):
    for i in range(0, len(pcm), chunk): dec.feed(pcm[i:i + chunk])
    dec.close()


def test_png_roundtrip(tmp_path):
    a = (np.arange(30 * 40 * 3) % 251).astype(np.uint8).reshape(30, 40, 3)
    I.write_png(str(tmp_path / "x.png"), a, rgb=True)
    assert (read_png(str(tmp_path / "x.png")) == a).all()


def fax_audio(lines=60, offset_px=300):
    """Start tone 3 s, 25 phasing lines (white, black pulse at the start), a chart (a left-right ramp with a black
    stripe every 10th line), stop tone 2 s. The transmission starts mid-line (offset_px) like a receiver joining late."""
    W = 1809; spl = 0.5
    def line_freqs(px): return 1500 + np.asarray(px, float) / 255 * 800
    seq = [(1900, 0.5)]
    sq = np.where((np.arange(int(3 * 600)) // 1) % 2 == 0, 1500, 2300)          # 300 Hz black/white = 600 changes/s
    seq.append((np.repeat(sq, 1), 3.0))
    ph = np.full(W, 255.0); ph[:int(W * 0.05)] = 0
    phase = [np.roll(ph, offset_px)] * 25
    ramp = np.linspace(0, 255, W)
    chart = [np.roll(np.zeros(W) if k % 10 == 0 else ramp, offset_px) for k in range(lines)]
    for row in phase + chart: seq.append((line_freqs(np.repeat(row, 4)), spl))
    sq = np.where(np.arange(int(2 * 900)) % 2 == 0, 1500, 2300); seq.append((sq, 2.0))
    seq.append((1900, 1.0))
    return tones(seq)


def test_wefax_start_phasing_chart_stop(tmp_path):
    done = []
    d = I.Decoder("wefax", str(tmp_path), "s1", 6.3386, on_done=done.append)
    feed(d, fax_audio())
    imgs = [json.load(open(tmp_path / f)) for f in os.listdir(tmp_path) if f.endswith(".json")]
    assert len(imgs) == 1 and imgs[0]["state"] == "done" and imgs[0]["aligned"] and done
    px = read_png(str(tmp_path / imgs[0]["file"]))
    assert px.shape[1] == 1809 and 55 <= px.shape[0] <= 62
    good = [r for r in px if r[100:1700].mean() > 60]                           # the ramp lines (not the black stripes)
    r = np.median(np.stack(good), 0)
    assert r[60] < 40 and r[1700] > 210 and np.all(np.diff(r[100:1700:100]) > 0)   # left edge found: dark left, bright right


def test_wefax_through_usb(tmp_path):
    """The same transmission as USB on the air: the receiver tunes 1.9 kHz below the assigned frequency."""
    a = fax_audio(lines=30).astype(float) / 32768
    up = np.repeat(a, 8)                                                         # 250 kS/s
    t = np.arange(len(up)) / A.FS_IN
    sig = np.fft.ifft(np.fft.fft(up) * (np.fft.fftfreq(len(up)) > 0) * 2)         # analytic: upper sideband only
    iq = (sig * np.exp(2j * np.pi * A.NARROW_OFFSET * t)).astype(np.complex64)
    dm = A.Demodulator("usb"); pcm = np.concatenate([dm.process(iq[i:i + 32768]) for i in range(0, len(iq), 32768)])
    d = I.Decoder("wefax", str(tmp_path), "s2", 6.3386); feed(d, pcm)
    imgs = [json.load(open(tmp_path / f)) for f in os.listdir(tmp_path) if f.endswith(".json")]
    assert imgs and imgs[0]["lines"] >= 25 and imgs[0]["aligned"]


def sstv_audio(code, bars=True):
    name, w, h, kind, t = I.SSTV_MODES[code]
    bits = [(code >> k) & 1 for k in range(7)]; bits.append(sum(bits) % 2)
    seq = [(1900, 0.3), (1200, 0.01), (1900, 0.3), (1200, 0.03)] + [((1100 if b else 1300), 0.03) for b in bits] + [(1200, 0.03)]
    # colour bars: red, green, blue, white, black (5 columns)
    cols = np.array([[255, 0, 0], [0, 255, 0], [0, 0, 255], [255, 255, 255], [0, 0, 0]], float)
    row = np.repeat(cols, w // 5 + 1, 0)[:w]
    f = lambda v: 1500 + np.asarray(v, float) / 255 * 800
    rgb2yuv = lambda c: (0.299 * c[:, 0] + 0.587 * c[:, 1] + 0.114 * c[:, 2],)
    Y = 0.299 * row[:, 0] + 0.587 * row[:, 1] + 0.114 * row[:, 2]
    U = np.clip((row[:, 2] - Y) / 1.772 + 128, 0, 255); V = np.clip((row[:, 0] - Y) / 1.402 + 128, 0, 255)
    lines = h // 2 if kind == "pd" else h
    for ln in range(lines):
        if kind == "martin":
            sy, p, c = t
            seq += [(1200, sy / 1000), (1500, p / 1000), (f(row[:, 1]), c / 1000), (1500, p / 1000), (f(row[:, 2]), c / 1000),
                    (1500, p / 1000), (f(row[:, 0]), c / 1000), (1500, p / 1000)]
        elif kind == "scottie":
            sy, p, c = t
            seq += [(1500, p / 1000), (f(row[:, 1]), c / 1000), (1500, p / 1000), (f(row[:, 2]), c / 1000),
                    (1200, sy / 1000), (1500, p / 1000), (f(row[:, 0]), c / 1000)]
        elif kind == "robot36":
            sy, p, ys, sep, p2, cs = t
            seq += [(1200, sy / 1000), (1500, p / 1000), (f(Y), ys / 1000), ((1500 if ln % 2 == 0 else 2300), sep / 1000),
                    (1900, p2 / 1000), (f(V if ln % 2 == 0 else U), cs / 1000)]
        else:
            sy, p, c = t
            seq += [(1200, sy / 1000), (1500, p / 1000), (f(Y), c / 1000), (f(V), c / 1000), (f(U), c / 1000), (f(Y), c / 1000)]
    seq.append((1900, 0.5))
    return tones(seq), w, h


def check_bars(px, w):
    mid = px[px.shape[0] // 3: 2 * px.shape[0] // 3]
    col = lambda k: np.median(mid[:, int((k + 0.5) * w / 5)], 0)
    r, g, b, white, black = (col(k) for k in range(5))
    assert r[0] > 180 and r[1] < 80 and r[2] < 80, r
    assert g[1] > 180 and g[0] < 80 and g[2] < 80, g
    assert b[2] > 180 and b[0] < 80 and b[1] < 80, b
    assert white.min() > 190 and black.max() < 60, (white, black)


def test_sstv_modes_decode_colour_bars(tmp_path):
    for code in (44, 60, 8, 95):                         # Martin M1, Scottie S1, Robot 36, PD 120 (the ISS's mode)
        folder = tmp_path / str(code)
        pcm, w, h = sstv_audio(code)
        noise = np.random.default_rng(code).normal(0, 600, len(pcm)).astype(np.int16)
        d = I.Decoder("auto", str(folder), "s", 145.8); feed(d, np.concatenate([np.zeros(20000, np.int16), pcm + noise]))
        imgs = [json.load(open(folder / f)) for f in os.listdir(folder) if f.endswith(".json")]
        assert len(imgs) == 1, (code, imgs)
        m = imgs[0]; assert m["kind"] == "sstv" and m["mode"] == I.SSTV_MODES[code][0] and m["state"] == "done", m
        px = read_png(str(folder / m["file"]))
        assert px.shape == (h, w, 3), (code, px.shape)
        check_bars(px, w)


def test_sstv_header_at_the_very_start_and_odd_chunks(tmp_path):
    pcm, w, h = sstv_audio(44)
    d = I.Decoder("sstv", str(tmp_path), "s", 145.8); feed(d, pcm, chunk=1000)
    m = [json.load(open(tmp_path / f)) for f in os.listdir(tmp_path) if f.endswith(".json")]
    assert len(m) == 1 and m[0]["mode"] == "Martin M1"
    check_bars(read_png(str(tmp_path / m[0]["file"])), w)


def test_noise_and_voice_make_no_pictures(tmp_path):
    rng = np.random.default_rng(1)
    noise = rng.normal(0, 4000, int(FS * 30)).astype(np.int16)
    t = np.arange(int(FS * 20)) / FS
    voice = (8000 * np.sin(2 * np.pi * (300 + 200 * np.sin(2 * np.pi * 3 * t)) * t) * (np.sin(2 * np.pi * 2 * t) > 0)).astype(np.int16)
    d = I.Decoder("auto", str(tmp_path), "s", 145.8); feed(d, np.concatenate([noise, voice]))
    assert not os.listdir(tmp_path)


def test_sstv_joined_in_the_middle_or_with_the_header_lost(tmp_path):
    for code in I.SSTV_MODES:
        folder = tmp_path / str(code)
        pcm, w, h = sstv_audio(code); cut = int(len(pcm) * 0.3)
        both = np.concatenate([pcm[cut:], np.zeros(int(FS), np.int16), sstv_audio(44)[0]])       # after it, a whole one with its header
        d = I.Decoder("sstv", str(folder), "s", 14.23); feed(d, both + np.random.default_rng(code).normal(0, 600, len(both)).astype(np.int16))
        m = sorted((json.load(open(folder / f)) for f in os.listdir(folder) if f.endswith(".json")), key=lambda m: m["id"])
        assert [x["mode"] for x in m] == [I.SSTV_MODES[code][0], "Martin M1"], (code, m)
        assert m[0]["joined"] and 0.6 * h < m[0]["lines"] < 0.76 * h and m[1]["lines"] == 256, (code, m)
        check_bars(read_png(str(folder / m[0]["file"])), w)


def test_sstv_tuning_goes_to_the_calling_frequency():
    import media
    assert media.lookup(14.2317, 0.002)["mhz"] == 14.23 and media.lookup(145.8, 0.01)["mhz"] == 145.8
    assert {c["tune"] for c in media.catalogue() if c["decoder"] == "sstv"} == {14.23, 21.34, 28.68, 7.171, 3.845, 145.8}


def test_a_whistle_is_not_a_fax_but_a_chart_joined_late_is(tmp_path):
    n = int(FS * 40); rng = np.random.default_rng(3)
    whistle = (9000 * np.sin(2 * np.pi * 1750 * np.arange(n) / FS) + rng.normal(0, 1200, n)).astype(np.int16)
    d = I.Decoder("wefax", str(tmp_path / "w"), "w", 3.6206); feed(d, whistle)
    assert not os.path.isdir(tmp_path / "w") or not os.listdir(tmp_path / "w")
    pcm = fax_audio(lines=70); d = I.Decoder("wefax", str(tmp_path / "c"), "c", 6.3386); feed(d, pcm[int(18 * FS):])       # after the phasing lines
    m = [json.load(open(tmp_path / "c" / f)) for f in os.listdir(tmp_path / "c") if f.endswith(".json")]
    assert len(m) == 1 and m[0]["lines"] > 40


def test_a_closed_squelch_is_not_a_tone(tmp_path):
    import audio
    r = np.random.default_rng(5); dem = audio.Demodulator("nfm"); d = I.Decoder("sstv", str(tmp_path), "q", 145.8); n = int(audio.FS_IN // 5)
    for _ in range(50): d.feed(dem.process((r.normal(size=n) + 1j * r.normal(size=n)).astype(np.complex64) * 0.1))
    assert not dem.open and d.tonal < 0.5 and not d.status()[0]["tones"]
    d = I.Decoder("sstv", str(tmp_path), "s", 145.8); feed(d, sstv_audio(8)[0]); assert d.tonal > 0.9
