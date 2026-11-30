# Konsumen REST (Blok E): python poll_consumer.py http://IP:5151/latest 1.0 300
import sys, time, csv, requests
url, interval, dur = sys.argv[1], float(sys.argv[2]), float(sys.argv[3])
seen = set(); rows = []; t0 = time.time()
with requests.Session() as s:
    while time.time() - t0 < dur:
        r = s.get(url, timeout=5).json(); now = int(time.time()*1000)
        for d in r:
            key = (d["node_id"], d["sequence_no"])
            if key not in seen:
                seen.add(key); rows.append((now, d["node_id"], d["sequence_no"], d["t_send"], now - d["t_send"]))
        time.sleep(interval)
with open(f"rest_consumer_{int(t0)}.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["t_recv_ms","node_id","sequence_no","t_send_ms","age_ms"]); w.writerows(rows)
print("unik diterima:", len(rows), "dalam", round(time.time()-t0), "detik")
