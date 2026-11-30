# Catat CPU proses tiap detik: python catat_cpu.py <nama_proses_atau_PID> 300  (pip install psutil)
import sys, time, csv, psutil
tgt, dur = sys.argv[1], float(sys.argv[2])
procs = [psutil.Process(int(tgt))] if tgt.isdigit() else [p for p in psutil.process_iter(["name","cmdline"]) if tgt in " ".join(p.info["cmdline"] or [])]
for p in procs: p.cpu_percent(None)
with open("cpu_log.csv","w",newline="") as f:
    w=csv.writer(f); w.writerow(["t_ms","cpu_percent"]); t0=time.time()
    while time.time()-t0<dur:
        time.sleep(1); w.writerow([int(time.time()*1000), sum(p.cpu_percent(None) for p in procs)/psutil.cpu_count()])
