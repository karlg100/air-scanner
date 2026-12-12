"""Hold an ESP32 on a CH340/CP210x auto-reset circuit in reset (EN low) for as long as this runs: RTS asserted, DTR not."""
import serial, sys, time, signal
s = serial.Serial(); s.port = sys.argv[1]; s.baudrate = 115200; s.dtr = False; s.rts = True; s.open()
s.dtr = False; s.rts = True
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
print("holding", sys.argv[1], "in reset", flush=True)
while True: time.sleep(3600)
