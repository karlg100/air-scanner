#!/usr/bin/env python3
"""air-scanner passive BLE scanner (raw HCI, runs as root).

Passive scanning only listens: the Pi's Bluetooth never sends scan requests, so it adds no RF of its
own to the measurements. Decodes names, manufacturer IDs and common advertisement types and stores a
rolling device table in the shared SQLite DB. Pauses automatically while the radio is quieted (rfkill).
"""
import os, time, socket, struct, sqlite3, logging, subprocess

DB_PATH = os.environ.get("AIRSCAN_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "airscan.db"))   # runs as root: not ~
DEV = int(os.environ.get("AIRSCAN_HCI", "0"))
FLUSH_S, KEEP_DAYS = 10, 7
log = logging.getLogger("ble")

COMPANY = {0x004C: "Apple", 0x0006: "Microsoft", 0x0075: "Samsung", 0x00E0: "Google", 0x0171: "Amazon",
           0x038F: "Xiaomi", 0x0087: "Garmin", 0x009E: "Bose", 0x05A7: "Sonos", 0x0969: "SwitchBot",
           0x0059: "Nordic", 0x000F: "Broadcom", 0x0002: "Intel", 0x001D: "Qualcomm", 0x02E5: "Espressif",
           0x0157: "Huami/Amazfit", 0x0822: "Adafruit", 0x0499: "Ruuvi", 0x0131: "Cypress", 0x0003: "IBM",
           0x01DA: "Logitech", 0x0310: "SGL Italia", 0x0BDA: "Realtek", 0x0A12: "Tile", 0x067C: "Tile",
           0x0001: "Nokia", 0x0046: "MediaTek", 0x0118: "Radius", 0x0590: "Govee", 0xEC88: "Govee",
           0x058E: "Meta", 0x0B1C: "Withings", 0x01A5: "Icon Health", 0x00D2: "Dialog", 0x0D7F: "Philips Hue", 0x03C1: "Ember", 0x0757: "Tile", 0x0D2C: "Eufy"}
SVC16 = {0xFE9F: ("Google", "Google service"), 0xFE2C: ("Google", "Google Fast Pair"), 0xFD6F: ("—", "Exposure notification"),
         0xFEAA: ("Google", "Eddystone beacon"), 0xFEED: ("Tile", "Tile tracker"), 0xFEEC: ("Tile", "Tile tracker"),
         0xFE95: ("Xiaomi", "Xiaomi sensor"), 0xFD3D: ("SwitchBot", "SwitchBot device"), 0xFCF1: ("Google", "Google device"),
         0xFD5A: ("Samsung", "Samsung SmartTag"), 0xFE07: ("Sonos", "Sonos"), 0xFEB9: ("LG", "LG device"),
         0xFDF0: ("Google", "Google device"), 0xFE03: ("Amazon", "Amazon Echo/Alexa"), 0xFE59: ("Nordic", "Nordic DFU"),
         0x181A: ("—", "Environmental sensor"), 0x180F: ("—", "Battery service"), 0x180D: ("—", "Heart-rate sensor"),
         0x1812: ("—", "Keyboard/mouse (HID)"), 0xFD84: ("Tile", "Tile tracker"), 0xFE78: ("HP", "HP printer")}
APPLE_TYPES = {0x06: "HomeKit accessory", 0x02: "iBeacon", 0x05: "AirDrop", 0x07: "AirPods / Beats", 0x09: "AirPlay target", 0x0A: "AirPlay source",
               0x0B: "Apple Watch", 0x0C: "Handoff", 0x0D: "Tethering", 0x0E: "Tethering", 0x0F: "Nearby Action",
               0x10: "iPhone / iPad / Mac nearby", 0x12: "AirTag / Find My", 0x16: "Apple device"}
ADV_TYPES = {0: "ADV_IND", 1: "ADV_DIRECT_IND", 2: "ADV_SCAN_IND", 3: "ADV_NONCONN_IND", 4: "SCAN_RSP"}

def parse_ad(data):
    out = dict(name=None, company=None, kind=None, vendor=None, svc=[], tx=None)
    i = 0
    while i + 1 < len(data):
        ln = data[i]
        if ln == 0 or i + 1 + ln > len(data): break
        t, v = data[i + 1], data[i + 2:i + 1 + ln]
        if t in (0x08, 0x09):
            try: out["name"] = v.decode("utf-8", "replace").strip("\x00")[:40]
            except Exception: pass
        elif t == 0xFF and len(v) >= 2:
            cid = v[0] | v[1] << 8; out["company"] = cid; out["vendor"] = COMPANY.get(cid, f"0x{cid:04X}")
            if cid == 0x004C and len(v) >= 3: out["kind"] = APPLE_TYPES.get(v[2], "Apple device")
            elif cid == 0x0006: out["kind"] = "Microsoft device (Swift Pair / CDP)"
        elif t in (0x02, 0x03) and len(v) >= 2:
            for k in range(0, len(v) - 1, 2): out["svc"].append(v[k] | v[k + 1] << 8)
        elif t == 0x16 and len(v) >= 2:
            out["svc"].append(v[0] | v[1] << 8)
        elif t == 0x0A and len(v) == 1:
            out["tx"] = struct.unpack("b", v)[0]
        i += 1 + ln
    for u in out["svc"]:
        if u in SVC16:
            ven, kind = SVC16[u]
            out["kind"] = out["kind"] or kind
            if ven != "—": out["vendor"] = out["vendor"] or ven
    return out

def hci_cmd(sock, ogf, ocf, params=b""):
    sock.send(struct.pack("<BHB", 0x01, (ogf << 10) | ocf, len(params)) + params)

def own_db(path):
    """Running as root, give the database AND its -wal/-shm files to whoever owns the data folder. On a fresh install this
    service can be the one that creates them, and root-owned WAL files make the database read-only for everything else."""
    try: st = os.stat(os.path.dirname(path))
    except OSError: return
    for f in (path, path + "-wal", path + "-shm"):
        try: os.chown(f, st.st_uid, st.st_gid)
        except OSError: pass

class Scanner:
    def __init__(self):
        self.devs = {}; self.reports = 0; self.last_flush = time.time()
        os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
        self.db = sqlite3.connect(DB_PATH, timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS ble_dev (addr TEXT PRIMARY KEY, addr_type INTEGER, first_seen REAL, last_seen REAL,
            name TEXT, company INTEGER, vendor TEXT, kind TEXT, adv_type TEXT, rssi_last INTEGER, rssi_max INTEGER, count INTEGER);
        CREATE INDEX IF NOT EXISTS ble_dev_last ON ble_dev(last_seen);
        CREATE TABLE IF NOT EXISTS ble_stats (ts REAL PRIMARY KEY, reports INTEGER, devices INTEGER);
        """)
        own_db(DB_PATH)

    def open(self):
        subprocess.run(["/usr/bin/hciconfig", f"hci{DEV}", "up"], capture_output=True)
        s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_RAW, socket.BTPROTO_HCI)
        s.bind((DEV,))
        s.setsockopt(socket.SOL_HCI, socket.HCI_FILTER, struct.pack("<IIIHxx", 1 << 4, 0xFFFFFFFF, 0xFFFFFFFF, 0))  # struct hci_filter is 16 bytes with padding
        hci_cmd(s, 0x08, 0x000C, bytes([0, 0]))                                  # scan off
        time.sleep(0.1)
        # passive, interval 50 ms, window 20 ms (40% duty keeps Wi-Fi coexistence reasonable)
        hci_cmd(s, 0x08, 0x000B, struct.pack("<BHHBB", 0x00, 0x0050, 0x0020, 0x00, 0x00))
        time.sleep(0.1)
        hci_cmd(s, 0x08, 0x000C, bytes([1, 0]))                                  # scan on, no duplicate filter
        s.settimeout(1.0)
        log.info("passive LE scan running on hci%d", DEV)
        return s

    def handle(self, pkt):
        if len(pkt) < 5 or pkt[0] != 0x04 or pkt[1] != 0x3E or pkt[3] != 0x02: return
        n, i = pkt[4], 5
        for _ in range(n):
            if i + 9 > len(pkt): break
            evt, atype = pkt[i], pkt[i + 1]
            addr = ":".join(f"{b:02X}" for b in reversed(pkt[i + 2:i + 8]))
            dl = pkt[i + 8]; data = pkt[i + 9:i + 9 + dl]
            if i + 9 + dl >= len(pkt): break
            rssi = struct.unpack("b", pkt[i + 9 + dl:i + 10 + dl])[0]
            i += 10 + dl
            if rssi > 20: continue                                   # malformed report
            ad = parse_ad(data); now = time.time(); self.reports += 1
            d = self.devs.get(addr)
            if d is None:
                d = self.devs[addr] = dict(addr_type=atype, first_seen=now, name=None, company=None, vendor=None, kind=None,
                                           adv_type=None, rssi_max=-127, count=0)
            d["last_seen"] = now; d["rssi_last"] = rssi; d["rssi_max"] = max(d["rssi_max"], rssi); d["count"] += 1
            if evt != 4: d["adv_type"] = ADV_TYPES.get(evt, str(evt))
            for k in ("name", "company", "vendor", "kind"):
                if ad[k] is not None: d[k] = ad[k]

    def flush(self):
        now = time.time()
        rows = [(a, d["addr_type"], d["first_seen"], d["last_seen"], d["name"], d["company"], d["vendor"], d["kind"],
                 d["adv_type"], d["rssi_last"], d["rssi_max"], d["count"]) for a, d in self.devs.items()]
        self.db.executemany("""INSERT INTO ble_dev VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(addr) DO UPDATE SET last_seen=excluded.last_seen,
              name=COALESCE(excluded.name, ble_dev.name), company=COALESCE(excluded.company, ble_dev.company),
              vendor=COALESCE(excluded.vendor, ble_dev.vendor), kind=COALESCE(excluded.kind, ble_dev.kind),
              adv_type=COALESCE(excluded.adv_type, ble_dev.adv_type), rssi_last=excluded.rssi_last,
              rssi_max=MAX(excluded.rssi_max, ble_dev.rssi_max), count=ble_dev.count + excluded.count""", rows)
        self.db.execute("INSERT OR REPLACE INTO ble_stats VALUES (?,?,?)", (now, self.reports, len(self.devs)))
        if int(now) % 3600 < FLUSH_S:
            cut = now - KEEP_DAYS * 86400
            self.db.execute("DELETE FROM ble_dev WHERE last_seen < ?", (cut,))
            self.db.execute("DELETE FROM ble_stats WHERE ts < ?", (cut,))
        self.db.commit()
        self.devs = {}; self.reports = 0; self.last_flush = now

    def run(self):
        sock = None
        while True:
            try:
                if sock is None: sock = self.open()
                try:
                    pkt = sock.recv(512); self.handle(pkt)
                except socket.timeout:
                    pass
                if time.time() - self.last_flush >= FLUSH_S: self.flush()
            except OSError as e:
                # rfkill (quiet mode) or adapter reset: wait and reopen
                if self.devs: self.flush()
                log.warning("hci error (%s); retrying in 10 s", e)
                try:
                    if sock: sock.close()
                except Exception: pass
                sock = None; time.sleep(10)

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    Scanner().run()
