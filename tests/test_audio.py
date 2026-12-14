"""The audio demodulators recover a 1 kHz test tone from synthetic AM, broadcast FM, narrow FM, USB and LSB signals,
streamed in uneven chunks, and the squelch keeps noise quiet."""
import numpy as np
import audio as A

FS = A.FS_IN


def tone_of(pcm, fs=A.FS_AUDIO):
    """Dominant frequency (Hz) and how far it stands above the rest of the spectrum (dB)."""
    x = pcm[len(pcm) // 4:].astype(float)                     # skip filter/AGC start-up
    S = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2; f = np.fft.rfftfreq(len(x), 1 / fs)
    S[f < 100] = 0; k = int(np.argmax(S))
    band = (f > f[k] - 60) & (f < f[k] + 60)
    return f[k], 10 * np.log10(S[band].sum() / max(S[~band].sum(), 1e-12))


def run(mode, iq, chunks=(3000, 16384, 777, 40000)):
    d = A.Demodulator(mode); out = []; i = 0; j = 0
    while i < len(iq):
        n = chunks[j % len(chunks)]; out.append(d.process(iq[i:i + n])); i += n; j += 1
    return np.concatenate(out), d


def synth(mode, secs=1.0, f_tone=1000.0, snr_db=30, seed=0):
    rng = np.random.default_rng(seed); t = np.arange(int(FS * secs)) / FS
    m = np.sin(2 * np.pi * f_tone * t); off = A.MODES[mode]["offset"]          # the station sits `offset` above the LO
    if mode == "am": s = (1 + 0.6 * m) * np.exp(2j * np.pi * off * t)
    elif mode == "wfm": s = np.exp(2j * np.pi * np.cumsum(75e3 * 0.5 * m) / FS)
    elif mode == "nfm": s = np.exp(2j * np.pi * (off * t + np.cumsum(3e3 * m) / FS))
    elif mode == "usb": s = np.exp(2j * np.pi * (off + f_tone) * t)
    elif mode == "lsb": s = np.exp(2j * np.pi * (off - f_tone) * t)
    noise = (rng.normal(size=len(t)) + 1j * rng.normal(size=len(t))) * 10 ** (-snr_db / 20) / np.sqrt(2)
    return (s + noise).astype(np.complex64)


def test_each_mode_recovers_the_tone():
    for mode in ("am", "wfm", "nfm", "usb", "lsb"):
        pcm, d = run(mode, synth(mode))
        assert abs(len(pcm) - FS / A.DEC) <= 2, (mode, len(pcm))                    # 31250 samples per second, no drift
        f, snr = tone_of(pcm)
        assert abs(f - 1000) < 20 and snr > 15, (mode, f, snr)
        assert np.abs(pcm).max() > 5000                                             # AGC brings it up to a useful level


def test_wrong_sideband_is_rejected():
    pcm, _ = run("lsb", synth("usb"))
    assert np.abs(pcm[len(pcm) // 2:]).astype(float).std() < 0.2 * np.abs(run("usb", synth("usb"))[0][len(pcm) // 2:]).astype(float).std() \
        or tone_of(pcm)[1] < 5


def test_nfm_squelch_mutes_noise_then_opens():
    rng = np.random.default_rng(1); n = int(FS * 0.6)
    noise = ((rng.normal(size=n) + 1j * rng.normal(size=n)) * 0.01).astype(np.complex64)
    sig = synth("nfm", secs=0.6, snr_db=30)
    pcm, d = run("nfm", np.concatenate([noise, sig]), chunks=(8192,))
    half = len(pcm) * 6 // 12
    assert np.abs(pcm[half // 2: half - 1000]).max() == 0 and d.open                # quiet on noise, open on the signal
    assert np.abs(pcm[-5000:]).max() > 5000


def test_auto_mode():
    assert A.auto_mode(98.5) == "wfm" and A.auto_mode(121.5) == "am" and A.auto_mode(1.03) == "am"
    assert A.auto_mode(7.2) == "lsb" and A.auto_mode(14.2) == "usb" and A.auto_mode(162.55) == "nfm" and A.auto_mode(146.52) == "nfm"
