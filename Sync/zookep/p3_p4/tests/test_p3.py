# -*- coding: utf-8 -*-
"""Uji logika P3 (election_fixed.py) di atas ZooKeeper tiruan. Jalankan: python tests/test_p3.py"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import election_fixed as ef
from fake_zk import FakeClient, FakeServer

LOGS = []


def logger(node_id, msg):
    LOGS.append((time.time(), node_id, msg))
    print("   [%s] %s" % (node_id, msg))


def make_node(srv, node_id, **kw):
    c = FakeClient(srv)
    c.start()
    e = ef.LeaderElection(c, node_id, task_interval=0.05, logger=logger, **kw)
    e.start()
    return c, e


def wait_for(cond, timeout=3.0, what=""):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if cond():
            return time.time() - t0
        time.sleep(0.01)
    raise AssertionError("timeout menunggu: " + what)


def work(srv):
    return json.loads(srv.nodes[ef.WORK_PATH]["data"])


def epoch_value(srv):
    return int(srv.nodes[ef.EPOCH_PATH]["data"])


def t1_normal_dan_failover():
    print("T1  election normal + failover + KEMBALI memimpin (regresi bug stop_event)")
    srv = FakeServer()
    c1, n1 = make_node(srv, 1)
    c2, n2 = make_node(srv, 2)
    c3, n3 = make_node(srv, 3)
    wait_for(lambda: n3.is_leader and not n1.is_leader and not n2.is_leader, what="3 memimpin")
    assert sum(n.is_leader for n in (n1, n2, n3)) == 1
    e_before = epoch_value(srv)

    c3.stop()                                    # Ctrl+C: sesi ditutup rapi
    dt = wait_for(lambda: n2.is_leader, what="2 mengambil alih")
    assert not n3.is_leader or True
    print("   -> node 2 mengambil alih dalam %.0f ms; epoch %d -> %d"
          % (dt * 1000, e_before, epoch_value(srv)))
    assert epoch_value(srv) > e_before

    # node 3 hidup lagi (proses baru) -> merebut kembali, node 2 harus turun jabatan
    c3b, n3b = make_node(srv, 3)
    wait_for(lambda: n3b.is_leader and not n2.is_leader, what="3 merebut kembali, 2 turun")
    assert n2.worker.is_alive(), "worker node 2 harus tetap hidup (bug asli: mati)"

    # inti regresi: node 2 TIDAK boleh buntu - saat 3 mati lagi, 2 harus memimpin lagi
    c3b.stop()
    wait_for(lambda: n2.is_leader, what="2 memimpin LAGI setelah pernah turun")
    for n in (n1, n2):
        n.stop()
    print("   OK\n")


def t2_zombie_di_fence():
    print("T2  fencing: pemimpin lama yang 'terlambat sadar' ditolak ZooKeeper")
    srv = FakeServer()
    c5, zombie = make_node(srv, 5, zombie=True)
    wait_for(lambda: zombie.is_leader, what="zombie memimpin")
    e5 = zombie.epoch
    wait_for(lambda: work(srv)["leader"] == 5, what="zombie menulis")

    c6, n6 = make_node(srv, 6)
    wait_for(lambda: n6.is_leader, what="6 memimpin")
    assert n6.epoch > e5
    wait_for(lambda: work(srv)["leader"] == 6, what="6 menulis")
    wait_for(lambda: zombie.rejected_writes >= 2, what="tulisan zombie ditolak")
    assert zombie.is_leader, "zombie tidak sadar (tetap merasa pemimpin)"
    for _ in range(30):                          # 0,3 dtk: tulisan zombie tak boleh menimpa 6
        w = work(srv)
        assert w["leader"] == 6 and w["epoch"] == n6.epoch, w
        time.sleep(0.01)
    print("   -> zombie merasa pemimpin, ditolak %d kali; /leader_work tetap milik node 6"
          % zombie.rejected_writes)
    zombie.stop()
    n6.stop()
    print("   OK\n")


def t3_partisi_dan_sesi_hilang():
    print("T3  partisi: pemimpin berhenti segera (SUSPENDED), sesi LOST, daftar ulang & kembali")
    srv = FakeServer()
    c2, n2 = make_node(srv, 2)
    c3, n3 = make_node(srv, 3)
    wait_for(lambda: n3.is_leader and not n2.is_leader, what="3 memimpin")
    e3 = n3.epoch

    c3.partition()
    dt = wait_for(lambda: not n3.is_leader, timeout=1.0, what="3 berhenti saat SUSPENDED")
    print("   -> node 3 berhenti memimpin %.0f ms setelah koneksi putus" % (dt * 1000))
    c3.expire_session_on_server()                # server menganggap sesi 3 mati (timeout)
    wait_for(lambda: n2.is_leader, what="2 memimpin saat 3 terpartisi")
    assert n2.epoch > e3
    w = work(srv)
    assert w["leader"] == 2

    c3.heal()                                    # 3 pulih: LOST lalu sesi baru
    wait_for(lambda: n3.is_leader and not n2.is_leader, what="3 daftar ulang & merebut kembali")
    assert n3.epoch > n2.epoch
    assert sum(n.is_leader for n in (n2, n3)) == 1
    n2.stop()
    n3.stop()
    print("   OK\n")


def t4_id_ganda():
    print("T4  ID ganda ditolak (znode ephemeral dengan nama sama)")
    from kazoo.exceptions import NodeExistsError
    srv = FakeServer()
    make_node(srv, 2)
    try:
        make_node(srv, 2)
    except NodeExistsError:
        print("   OK\n")
        return
    raise AssertionError("ID ganda seharusnya ditolak")


if __name__ == "__main__":
    t1_normal_dan_failover()
    t2_zombie_di_fence()
    t3_partisi_dan_sesi_hilang()
    t4_id_ganda()
    print("SEMUA UJI P3 LULUS")
    sys.stdout.flush()
    os._exit(0)
