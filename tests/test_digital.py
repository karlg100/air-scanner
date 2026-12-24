"""P25 and DMR: error correction, the speech codec, whole calls on the air, weak signals, and what the call log makes of them."""
import random, sqlite3
import numpy as np
import audio, channels, digital
import radio_tx as TX
from digital import fec, imbe

FS = audio.FS_AUDIO
VOWEL, F0 = TX.vowel(54)


def hear(levels, kind, noise=0.0, offset=0.0, chunk=1024, make=digital.Session):
    r = np.random.default_rng(5); x = TX.modulate(levels, FS, kind) / 5000
    x = np.concatenate([r.normal(size=3000) * 0.8, x + offset / 5000 + r.normal(size=len(x)) * noise, r.normal(size=3000) * 0.8]); s = make(); out = []
    for i in range(0, len(x), chunk):
        y = s.feed(x[i:i + chunk])
        if y is not None: out.append(y)
    return s, np.concatenate(out) if out else np.zeros(0, np.int16)


def test_codes_correct_what_they_promise():
    R = random.Random(1)
    for c, t in ((fec.GOLAY23, 3), (fec.GOLAY24, 3), (fec.QR16, 2), (fec.P25_15, 1), (fec.P25_10, 1), (fec.DMR_15, 1), (fec.DMR_13, 1), (fec.DMR_16, 1), (fec.DMR_7, 1)):
        n = c.n + getattr(c, "ext", False)
        for _ in range(60):
            d = R.randrange(1 << c.k); w = c.encode(d)
            for i in R.sample(range(n), t): w ^= 1 << i
            assert c.decode(w) == (d, t)
    for G, m, n, par in ((fec.GF64, 6, 24, 12), (fec.GF64, 6, 24, 8), (fec.GF64, 6, 36, 16), (fec.GF256, 8, 12, 3)):
        for _ in range(60):
            d = [R.randrange(1 << m) for _ in range(n - par)]; w = G.encode(d, par); f = R.randint(0, par); bad = R.sample(range(n), f + (par - f) // 2)
            for p in bad: w[p] ^= R.randrange(1, 1 << m)
            assert G.decode(w, par, bad[:f])[0] == d                      # some known bad, some not
    w = fec.nid_encode(0x37F, 5)
    for i in R.sample(range(1, 64), 11): w ^= 1 << i
    assert fec.nid_decode(w) == (0x37F, 5, 11)
    b = bytes(range(40, 52)); lv = np.array(fec.trellis_encode(b)) + np.random.default_rng(0).normal(size=98) * 0.5; assert fec.trellis_decode(lv) == b
    lc = TX.dmr_lc(91, 3101); x = fec.emb_lc_encode(lc); x[17] ^= 1; assert fec.emb_lc_decode(x) == lc
    bits = [R.randrange(2) for _ in range(96)]; e = fec.bptc_encode(bits); e[5] ^= 1; e[100] ^= 1; assert fec.bptc_decode(e)[0] == bits


def test_speech_codec():
    for L in range(9, 57):
        Y = imbe.Layout(L); assert len(set(Y.order)) == 88 == sum(Y.w)            # every bit has its place, whatever the pitch
    # the frame every P25 radio sends for silence, as published
    b = [x for v in bytes.fromhex("040CFD7BFB7DF27B3D9E45") for x in fec.to_bits(v, 8)]; U = []; p = 0
    for n in imbe._U: U.append(fec.to_int(b[p:p + n])); p += n
    d = imbe.Decoder(); x = np.concatenate([d.frame(imbe.pack(U)) for _ in range(10)]); assert np.abs(x).max() < 20
    d = imbe.Decoder(); x = np.concatenate([d.frame(f) for f in VOWEL])[1600:]
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)))); f = np.fft.rfftfreq(len(x), 1 / 8000); at = lambda h: S[np.abs(f - h * F0) < 6].max()
    assert at(5) > 5 * at(2) and at(9) > 3 * at(7) and at(5.5) < 0.05 * at(5)      # formants, and nothing between harmonics
    r = np.random.default_rng(0); d.reset(); assert np.mean([np.abs(d.frame(r.integers(0, 2, 144))).max() > 0 for _ in range(100)]) < 0.1      # noise isn't speech


def test_p25_through_noise_and_mistuning():
    call = TX.p25_call(0x37F, 1001, 4021, VOWEL)
    for noise, off, chunk in ((0, 0, 1024), (0.1, 1200, 4096), (0.12, -1200, 333)):
        s, pcm = hear(call, "p25", noise, off, chunk); i = s.info
        assert (s.kind, i["nac"], i["tg"], i["unit"], i["enc"], s.ended) == ("P25", "37F", 1001, 4021, False, True) and len(pcm) == int(54 * 0.02 * FS)
    s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL, header=False), "p25"); assert s.info["enc"] is False and len(pcm) == int(54 * 0.02 * FS)      # joined late
    assert digital.describe("P25", s.info) == "P25 · talkgroup 1001 · radio 4021 · NAC 37F"


def test_encrypted_speech_is_never_decoded():
    for header in (True, False):
        s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL, alg=0x84, header=header), "p25"); assert len(pcm) == 0 and s.info["enc"] and s.info["alg"] == "AES-256"
    # an encrypted reply straight after a clear call
    s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL) + TX.p25_call(0x37F, 1001, 4022, VOWEL, alg=0x84, header=False), "p25")
    assert len(pcm) == int(54 * 0.02 * FS) and s.info["enc"] and s.info["units"] == [4021, 4022]


def test_noise_is_not_read_as_encryption():
    from digital import p25
    r = np.random.default_rng(3); right = wrong = 0; es = bytes(9) + bytes([0x80, 0, 0]); b = [x for v in es for x in fec.to_bits(v, 8)]
    B = np.array([fec.to_bits(fec.P25_10.encode(v), 10) for v in fec.GF64.encode([fec.to_int(b[i:i + 6]) for i in range(0, 96, 6)], 8)])
    for ber in (0.05, 0.2, 0.5):
        for _ in range(200):
            q = [fec.P25_10.decode(fec.to_int(w)) for w in B ^ (r.random(B.shape) < ber)]
            x = p25.hexbits([v[0] if v else 0 for v in q], 8, [i for i, v in enumerate(q) if v is None])
            right += x == es; wrong += x is not None and x != es
    assert right > 160 and wrong <= 2
    for nz in (0.4, 0.5):                                                    # too weak for the talkgroup, but still plainly not encrypted
        s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL * 3, header=False), "p25", nz); assert s.info["enc"] is False and len(pcm)
        s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL * 3, alg=0x84, header=False), "p25", nz); assert s.info.get("enc") is None and not len(pcm)
    # a call known to be encrypted stays so, even if a damaged block looks almost plain
    es = bytes(9) + bytes([0x84, 0, 1]); b = [x for v in es for x in fec.to_bits(v, 8)]; w = [x for v in fec.GF64.encode([fec.to_int(b[i:i + 6]) for i in range(0, 96, 6)], 8) for x in fec.to_bits(fec.P25_10.encode(v), 10)]
    for i in (38, 49, 59, 66, 101, 120, 121, 138, 140, 141, 162, 163, 183, 214, 220, 222): w[i] ^= 1
    a = np.zeros(2 * 864, int)
    for i in range(24): p = p25.EXTRA[i // 4] + 5 * (i % 4); a[2 * p:2 * p + 10] = w[10 * i:10 * i + 10]
    d = p25.Decoder(); d._crypt(0x84, 1); d.heard = 0.0; out = []; d._ldu(a[::2] * 2 + a[1::2], p25.LDU2, 0.0, out); assert d.info["enc"] and not out
    # an unknown algorithm counts once it's repeated; until then the speech waits, and it plays if the call turns out to be clear
    d = p25.Decoder(); d._crypt(0xCE, 5); assert "enc" not in d.info
    d._crypt(0x80, 0); assert d.info["enc"] is False
    d._crypt(0xCE, 5); d._crypt(0xCE, 5); assert d.info["enc"] and d.info["alg"] == "algorithm CE"


def test_dmr_says_who_is_talking():
    for k in (dict(), dict(slot=2, cc=7, header=False), dict(enc=True), dict(private=True)):
        s, pcm = hear(TX.dmr_call(91, 3101, **k), "dmr", 0.08, 500); i = s.info
        assert (s.kind, i["cc"], i["slot"], i["unit"], i["enc"]) == ("DMR", k.get("cc", 1), k.get("slot", 1), 3101, k.get("enc", False)) and len(pcm) == 0
        assert i["to" if k.get("private") else "tg"] == 91


def test_two_dmr_calls_at_once_keep_their_own_numbers():
    a, b = TX.dmr_call(91, 3101, frames=6), TX.dmr_call(92, 3102, frames=6, slot=2); x = []
    for i in range(0, len(a), 288): x += a[i:i + 144] + b[i + 144:i + 288]
    seen = set(); d = next(m for m in digital.modes() if m.NAME == "DMR").Decoder()
    y = TX.modulate(x, FS, "dmr") / 5000
    for i in range(0, len(y), 256):
        d.feed(y[i:i + 256]); v = d.info
        if v.get("unit"): seen.add((v.get("slot"), v.get("tg"), v["unit"], tuple(v["units"])))
    assert seen and seen <= {(1, 91, 3101, (3101,)), (2, 92, 3102, (3102,))}


def test_short_second_call_is_heard():
    """After a pause, a header that says "clear" counts for the voice that follows it, even if that is a single stretch."""
    s, pcm = hear(TX.p25_call(0x37F, 1001, 4021, VOWEL) + [0] * 3360 + TX.p25_call(0x37F, 1001, 4022, VOWEL[:9]), "p25")
    assert len(pcm) == int(54 * 0.02 * FS) + int(9 * 0.02 * FS) and s.info["units"] == [4021, 4022]


def test_control_channel():
    m = [(0x3B, 0xBEE00 << 36 | 0x1A2 << 24), (0x3D, 1 << 60 | 100 << 32 | int(851.00625e6 / 5)), (0, 0x1010 << 40 | 501 << 24 | 77)]
    s, _ = hear(TX.p25_control(0x1C2, m) * 8, "p25", 0.08); i = s.info
    assert i["control"] and i["system"] == "BEE00-1A2" and i["grants"][501] == {"mhz": 851.20625, "unit": 77, "enc": False}
    import follow
    assert follow.public(i)["grants"] == [{"mhz": 851.20625, "unit": 77, "enc": False, "tg": 501}] and "calls on talkgroup 501" in digital.describe("P25", i)


def test_listening_swaps_the_buzz_for_speech():
    L = digital.Listener(); r = np.random.default_rng(2); x = np.r_[TX.modulate(TX.p25_call(0x37F, 1001, 4021, VOWEL), FS, "p25") / 5000, r.normal(size=int(3 * FS)) * 0.8]
    buzz = np.full(1024, 9999, np.int16); out = [L.feed(x[i:i + 1024], buzz, i < 1.3 * FS) for i in range(0, len(x) - 1024, 1024)]; y = np.concatenate(out)
    assert all(len(o) == 1024 for o in out) and (y == 9999).sum() < 0.5 * FS and (np.abs(y[int(0.6 * FS):int(1.3 * FS)]) > 500).mean() > 0.3


def test_call_log():
    c = sqlite3.connect(":memory:")
    channels.add(c, [dict(mhz=155.85, agency="Littleton", cat="police", modes="p", tone="540 NAC"), dict(mhz=155.85, agency="Elsewhere", cat="police", modes="ap", tone="94.8"),
                     dict(mhz=460.1, agency="Works", modes="m"), dict(mhz=460.2, agency="Other digital", modes="n")], "manual")
    rows = channels.selected(c); assert [x["mhz"] for x in channels.follow_list(rows)] == [155.85, 460.1]
    k = dict(mhz=155.85, start=1e9, secs=3.0, tone=None, kind="P25", up=20.0, played=True, why="end", info=dict(nac="540", tg=1, unit=7, units=[7], enc=False))
    import time; t = time.time(); channels.call_add(c, dict(k, start=t - 100))
    d = dict(mhz=460.1, tone=None, kind="DMR", up=9.0, played=False, why="digital")
    for i, u in enumerate((5, 6)): channels.call_add(c, dict(d, start=t - 60 + 6 * i, secs=1.0, info=dict(cc=1, slot=1, tg=9, unit=u, units=[u], enc=False)))
    channels.call_add(c, dict(d, start=t - 40, secs=1.0, info=dict(cc=1, slot=1, tg=10, unit=5, units=[5], enc=False)))
    L = channels.calls(c, channels.selected(c))
    assert [(x["name"], x["info"]["tg"], x["secs"]) for x in L] == [("Works", 10, 1.0), ("Works", 9, 7.0), ("Littleton", 1, 3.0)] and L[1]["info"]["units"] == [5, 6]
    assert "talkgroup 9" in L[1]["text"] and channels.nac_value("NAC 37f") == "37F" and channels.nac_value("94.8 PL") is None
