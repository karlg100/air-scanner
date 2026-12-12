"""Grab output from a board that keeps re-enumerating: reopen /dev/ttyACM* as soon as it appears, read until it vanishes.
Prints each chunk with the time since start."""
import time, glob, os, sys
dur = float(sys.argv[1]) if len(sys.argv) > 1 else 12
t0 = time.time(); end = t0 + dur
while time.time() < end:
    ps = glob.glob("/dev/ttyACM*")
    if not ps: time.sleep(0.005); continue
    try: fd = os.open(ps[0], os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    except OSError: time.sleep(0.005); continue
    print(f"[{time.time()-t0:6.2f}] open {ps[0]}", flush=True)
    while time.time() < end:
        try:
            b = os.read(fd, 4096)
            if b:
                for ln in b.decode(errors="replace").splitlines():
                    if ln.strip(): print(f"[{time.time()-t0:6.2f}] {ln}", flush=True)
            else:                                  # EOF: the device went away (cdc_acm returns 0 after a disconnect)
                print(f"[{time.time()-t0:6.2f}] gone", flush=True); break
        except BlockingIOError: time.sleep(0.005)
        except OSError: print(f"[{time.time()-t0:6.2f}] gone", flush=True); break
    try: os.close(fd)
    except OSError: pass
