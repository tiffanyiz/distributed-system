# -*- coding: utf-8 -*-
"""
Bukti empiris bug stop_event pada election_node.py ASLI (bukan versi perbaikan).
Skenario: node 2 memimpin -> node 3 datang & merebut -> node 3 mati -> node 2 SEHARUSNYA
memimpin lagi. Pada kode asli, node 2 tidak pernah memimpin lagi.
Jalankan: python tests/test_original_bug.py <path ke election_node.py asli>
"""
import importlib.util
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from fake_zk import FakeClient, FakeServer

spec = importlib.util.spec_from_file_location("orig", sys.argv[1])
orig = importlib.util.module_from_spec(spec)
spec.loader.exec_module(orig)


def wait_for(cond, timeout, what):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return
        time.sleep(0.05)
    raise AssertionError("timeout: " + what)


srv = FakeServer()


def node(i):
    c = FakeClient(srv)
    c.start()
    c.ensure_path(orig.ELECTION_NODE)
    e = orig.LeaderElection(c, i, check_interval=0.1)
    e.start_election()
    return c, e


c2, n2 = node(2)
wait_for(lambda: n2.is_leader, 3, "node 2 memimpin")
c3, n3 = node(3)
wait_for(lambda: n3.is_leader, 3, "node 3 memimpin")
wait_for(lambda: not n2.is_leader, 10, "node 2 turun jabatan")     # join() menunggu sleep(5) leader_task
time.sleep(0.5)
print("setelah turun jabatan: thread pengecekan node 2 hidup? ->", n2.check_thread.is_alive())

c3.stop()                                                          # node 3 mati
time.sleep(3)
print("3 detik setelah node 3 mati: node 2 pemimpin? ->", n2.is_leader)
bug = (not n2.check_thread.is_alive()) and (not n2.is_leader)
print("BUG TEREPRODUKSI: node 2 buntu selamanya, cluster TANPA pemimpin" if bug
      else "bug tidak muncul")
sys.stdout.flush()
os._exit(0 if bug else 1)
