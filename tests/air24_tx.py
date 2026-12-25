"""Made-up Bluetooth and Zigbee transmitters, for testing air24.py and nearby.py: GFSK packets with real framing, whitening and CRC."""
import numpy as np
import air24, phy154


def gfsk(bits, fs, h=0.5, off_khz=0.0):
    """Gaussian FSK at 1 Mbit/s."""
    n = int(round(fs / 1e6)); s = np.repeat(2.0 * np.asarray(bits, float) - 1, n)
    t = np.arange(-n, n + 1) / n; g = np.exp(-2 * (np.pi * 0.5 * t) ** 2 / np.log(2)); g /= g.sum()
    return np.exp(2j * np.pi * np.cumsum(np.convolve(np.pad(s, n, mode="edge"), g, "same")[n:-n] * h / 2 * 1e6 + off_khz * 1e3) / fs)


def ble_bits(pdu, ch, aa=air24.ADV_AA, crc_state=air24.ADV_CRC):
    crc = air24.crc_step(crc_state, pdu); body = np.concatenate([np.unpackbits(np.frombuffer(pdu, np.uint8), bitorder="little"), air24.bits_of(crc, 24)])
    a = air24.bits_of(aa, 32)
    return np.concatenate([a[0] ^ (np.arange(8) & 1), a, body ^ air24.whitening(ch)[:len(body)]])


def mac(a): return bytes(int(x, 16) for x in a.split(":"))[::-1]
def adv(addr, data=b"\x02\x01\x06", kind=0, random=True): return bytes([kind | 64 * random, 6 + len(data)]) + mac(addr) + data
def scan_req(by, to): return bytes([3 | 64 | 128, 12]) + mac(by) + mac(to)
def connect(by, to, aa, crc_init, interval=24, hop=9):
    return bytes([5 | 64 | 128, 34]) + mac(by) + mac(to) + aa.to_bytes(4, "little") + crc_init.to_bytes(3, "little") + bytes([2]) + (0).to_bytes(2, "little") + \
        interval.to_bytes(2, "little") + (0).to_bytes(2, "little") + (72).to_bytes(2, "little") + b"\xff\xff\xff\xff\x1f" + bytes([hop | 32])


def classic_bits(lap, n=200, seed=0):
    s = air24.bits_of(air24.syncword(lap), 64); first = s[0] ^ 1
    return np.concatenate([[first, first ^ 1, first, first ^ 1], s, [s[-1] ^ 1, s[-1], s[-1] ^ 1, s[-1]], np.random.default_rng(seed).integers(0, 2, n)])


def zigbee_wave(psdu, fs):
    data = psdu + phy154.crc16_kermit(psdu).to_bytes(2, "little"); syms = [v for b in bytes([0, 0, 0, 0, 0xA7, len(data)]) + data for v in (b & 15, b >> 4)]
    return phy154.oqpsk_mod(np.concatenate([phy154.CHIPS[s] for s in syms]), fs)


class Air:
    """A stretch of the band: put() packets into it, then get() it with noise of power 1 per MHz."""
    def __init__(self, fc, ms, fs=8e6): self.fc, self.fs = fc, fs; self.x = np.zeros(int(ms * fs / 1e3), complex)
    def put(self, ms, mhz, wave, snr_db=25):
        i = int(ms * self.fs / 1e3); f = (mhz - self.fc) * 1e6
        self.x[i:i + len(wave)] += wave * 10 ** (snr_db / 20) * np.exp(2j * np.pi * f * np.arange(len(wave)) / self.fs)
    def get(self, seed=0):
        r = np.random.default_rng(seed); s = np.sqrt(self.fs / 1e6 / 2)
        return self.x + s * (r.normal(size=len(self.x)) + 1j * r.normal(size=len(self.x)))
