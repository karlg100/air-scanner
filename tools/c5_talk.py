import serial, time, sys
port = sys.argv[1]
s = serial.Serial(); s.port = port; s.baudrate = 115200; s.timeout = 0.3; s.write_timeout = 2; s.dtr = True; s.rts = True; s.open()
time.sleep(0.5); print("pending:", s.read(4096)[:300])
for cmd in [b"SYNC 901\n", b"INFO\n", b"CAPS\n"]:
    try: s.write(cmd)
    except Exception as e: print("write", cmd, "failed:", e); continue
    time.sleep(1.0); print(cmd.strip(), "->", s.read(2000)[:300])
