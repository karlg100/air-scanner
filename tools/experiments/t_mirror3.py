from espsdr import ESPSDR, spec_run
import numpy as np, subprocess, sys, time          # argument: an address to ping, for example your router's
d = ESPSDR(baud=230400, run_baud=None)
d.cmd("GAIN MANUAL 60")
for rate, rcode, bw, lo in ((40, 1, 36, 2437), (16, 6, 12, 2437), (80, 0, 67, 2427)):
    d.cmd(f"BANDWIDTH {bw}"); d.cmd(f"FREQ {lo}")
    p = subprocess.Popen(["ping","-q","-i","0.003","-s","1400","-w","30",sys.argv[1]],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    time.sleep(0.5); acc=[]
    for _ in range(12):
        x,_ = d.cap16(4096, rcode); X = x.reshape(-1,256)*np.hanning(256)
        acc.append(np.abs(np.fft.fftshift(np.fft.fft(X,axis=1),axes=1))**2)
    raw = 10*np.log10(np.concatenate(acc).mean(0))
    sp_m = np.array([f[3] for f in spec_run(d, 2000, rcode, 256, 0, mirror=True)[2]]).mean(0)
    sp_n = np.array([f[3] for f in spec_run(d, 2000, rcode, 256, 0, mirror=False)[2]]).mean(0)
    p.terminate()
    m = slice(24, 232)
    print(f"{rate} MS/s LO {lo}: corr with mirror-fix {np.corrcoef(raw[m], sp_m[m])[0,1]:+.2f}   without {np.corrcoef(raw[m], sp_n[m])[0,1]:+.2f}", flush=True)
d.close()
