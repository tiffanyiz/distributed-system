# -*- coding: utf-8 -*-
"""Uji logika P4 (CAS + benchmark) di atas ZooKeeper tiruan. Jalankan: python tests/test_p4.py"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import bench_p4
from cas_balance import cas_modify
from fake_zk import FakeClient, FakeServer


def client(srv):
    c = FakeClient(srv)
    c.start()
    return c


def scenario(srv, use_cas):
    """Padanan A (+500, 'berpikir' lama) dan B (-300, cepat) dari LAM, tanpa lock."""
    adm = client(srv)
    adm.create("/balance", b"1000")
    out = {}

    def run(name, amount, think, delay):
        time.sleep(delay)
        zk = client(srv)
        if use_cas:
            out[name] = cas_modify(zk, "/balance", amount, think=think)
        else:
            data, _ = zk.get("/balance")
            time.sleep(think)
            zk.set("/balance", str(int(data) + amount).encode())
            out[name] = None

    ta = threading.Thread(target=run, args=("A", 500, 0.4, 0.0))
    tb = threading.Thread(target=run, args=("B", -300, 0.0, 0.05))
    ta.start(); tb.start(); ta.join(); tb.join()
    return int(adm.get("/balance")[0]), out


def t1_skenario_AB():
    print("T1  skenario A/B (padanan 3A/3B/3D)")
    final_none, _ = scenario(FakeServer(), use_cas=False)
    print("   tanpa kontrol : saldo akhir =", final_none, "(benar = 1200)")
    assert final_none != 1200, "tanpa kontrol harus terjadi lost update"
    final_cas, out = scenario(FakeServer(), use_cas=True)
    print("   CAS           : saldo akhir =", final_cas, "| A bentrok =", out["A"]["conflicts"],
          "| B bentrok =", out["B"]["conflicts"])
    assert final_cas == 1200
    assert out["A"]["conflicts"] == 1 and out["B"]["conflicts"] == 0
    print("   OK\n")


def t2_benchmark():
    print("T2  benchmark: kebenaran tiap mode (bukan angka kinerja - server tiruan!)")
    srv = FakeServer()
    make = lambda: FakeClient(srv)
    rows = {}
    for mode in ("none", "lock", "cas"):
        rows[mode] = bench_p4.run_case(make, mode, workers=4, ops=15, think=0.003)
        r = rows[mode]
        print("   %-4s final=%d/%d lost=%d retries=%d conflict=%.1f%%"
              % (mode, r["final"], r["expected"], r["lost_updates"], r["retries"],
                 r["conflict_rate_pct"]))
    assert rows["lock"]["final"] == rows["lock"]["expected"]
    assert rows["cas"]["final"] == rows["cas"]["expected"]
    assert rows["cas"]["retries"] > 0, "dengan 4 worker harus ada bentrok"
    assert rows["none"]["lost_updates"] > 0, "tanpa kontrol harus ada lost update"
    print("   OK\n")


def t3_max_retries():
    print("T3  max_retries: klien menyerah dengan ok=False, tidak berputar selamanya")
    srv = FakeServer()
    zk = client(srv)
    zk.create("/x", b"0")
    # penulis lain terus menaikkan versi di sela-sela baca & tulis
    stop = threading.Event()

    def churn():
        w = client(srv)
        while not stop.is_set():
            w.set("/x", b"0")
            time.sleep(0.0005)
    th = threading.Thread(target=churn); th.start()
    res = cas_modify(zk, "/x", 1, think=0.01, max_retries=5, base_backoff=0.0005)
    stop.set(); th.join()
    print("   hasil:", res)
    assert res["ok"] is False
    print("   OK\n")


if __name__ == "__main__":
    t1_skenario_AB()
    t2_benchmark()
    t3_max_retries()
    print("SEMUA UJI P4 LULUS")
    sys.stdout.flush()
    os._exit(0)
