#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
P3 - Leader election gaya Bully (ID terbesar menang), versi PERBAIKAN dari election_node.py.

Perubahan dibanding election_node.py
------------------------------------
1. BUG stop_event.
   Asli: leader_task() dan periodic_check() memakai SATU stop_event. Saat node kehilangan
   kepemimpinan, stop_leader_task() memanggil stop_event.set() -> thread pengecekan ikut
   berhenti selamanya (loop `while not stop_event.is_set()` keluar). Node tsb tidak pernah
   bisa menjadi pemimpin lagi.
   Sekarang: `shutdown` (matikan proses) dan `term_stop` (satu event BARU per masa jabatan
   pemimpin) dipisah. Mengakhiri masa jabatan tidak pernah menyentuh `shutdown`.

2. POLLING -> ChildrenWatch.
   Asli: setiap node membaca daftar child tiap 5 detik. Sekarang: ZooKeeper memberi tahu
   perubahan (ChildrenWatch). Callback watch TIDAK mengerjakan apa pun selain membangunkan
   thread worker (callback kazoo berjalan di thread milik kazoo dan tidak boleh memblokir).

3. EPOCH / FENCING TOKEN.
   Znode /leader_epoch menyimpan nomor epoch. Node yang menjadi pemimpin menaikkan epoch
   dengan compare-and-set (set(..., version=v), ulangi bila BadVersionError) dan mencatat
   `version` znode itu sebagai tokennya. Setiap tugas pemimpin menulis ke /leader_work lewat
   TRANSAKSI ZooKeeper: check(/leader_epoch, version=token) + set_data(/leader_work, ...).
   Bila pemimpin baru sudah menaikkan epoch, check gagal dan tulisan pemimpin lama ditolak
   oleh ZooKeeper sendiri - bukan oleh klien yang mungkin sedang "tidur" / terpartisi.

4. KETAHANAN SESI.
   Listener state: pada SUSPENDED/LOST pemimpin berhenti bertugas SEGERA (tidak lagi bisa
   membuktikan bahwa ia masih pemimpin). Setelah sesi baru terbentuk, znode ephemeral
   didaftarkan ulang.

Cara pakai
----------
    python election_fixed.py <node_id> [--hosts 127.0.0.1:2181] [--timeout 10] [--interval 2]
                                       [--zombie]

--zombie : MENIRU proses yang terlambat sadar (mis. jeda GC / terpartisi lalu pulih):
           mengabaikan notifikasi dan tidak mau turun jabatan. Hanya fencing di sisi
           ZooKeeper yang tersisa sebagai pelindung -> tulisannya harus DITOLAK.
"""
import argparse
import json
import sys
import threading
import time

from kazoo.client import KazooClient
from kazoo.exceptions import BadVersionError, KazooException, NodeExistsError
from kazoo.protocol.states import KazooState

ZK_HOSTS = "127.0.0.1:2181"
ELECTION_PATH = "/leader_election_priority"   # sama dengan election_node.py
EPOCH_PATH = "/leader_epoch"
WORK_PATH = "/leader_work"


def log(node_id, msg):
    now = time.time()
    stamp = time.strftime("%H:%M:%S", time.localtime(now)) + ".%03d" % (int(now * 1000) % 1000)
    print("%s [%s] %s" % (stamp, node_id, msg), flush=True)


class LeaderElection:
    def __init__(self, zk, node_id, task_interval=2.0, zombie=False, logger=log):
        self.zk = zk
        self.node_id = node_id
        self.node_name = "node-%s" % node_id
        self.node_path = "%s/%s" % (ELECTION_PATH, self.node_name)
        self.task_interval = task_interval
        self.zombie = zombie
        self._logger = logger

        self.shutdown = threading.Event()   # (A) matikan seluruh proses
        self.wakeup = threading.Event()     # minta worker mengevaluasi ulang
        self._mu = threading.Lock()
        self.connected = True
        self.is_leader = False
        self.epoch = None
        self.rejected_writes = 0
        self._term_stop = None              # (B) event per masa jabatan, dibuat baru tiap kali
        self._leader_thread = None
        self._last_leader = None
        self.worker = None

    # ------------------------------------------------------------------ util
    def log(self, msg):
        self._logger(self.node_id, msg)

    @staticmethod
    def priority(name):
        try:
            return int(name.split("-", 1)[1])
        except (IndexError, ValueError):
            return -1

    # ------------------------------------------------------------ start/stop
    def start(self):
        self.zk.ensure_path(ELECTION_PATH)
        self.zk.ensure_path(WORK_PATH)
        try:
            self.zk.create(EPOCH_PATH, b"0")
        except NodeExistsError:
            pass
        self.zk.add_listener(self._on_state)

        try:
            self.zk.create(self.node_path, b"", ephemeral=True)
        except NodeExistsError:
            self.log("ID %s sudah dipakai (%s ada). Bila proses lama baru di-kill -9, "
                     "tunggu session timeout lalu coba lagi." % (self.node_id, self.node_path))
            raise
        self.log("terdaftar sebagai %s" % self.node_path)

        self.worker = threading.Thread(target=self._worker, name="worker-%s" % self.node_id,
                                       daemon=True)
        self.worker.start()

        @self.zk.ChildrenWatch(ELECTION_PATH)
        def _children_changed(children):          # dipanggil sekali saat didaftarkan
            self.wakeup.set()

    def stop(self):
        self.shutdown.set()
        self.wakeup.set()
        self._end_term("proses dihentikan")
        t = self._leader_thread
        if t is not None and t.is_alive():
            t.join(timeout=self.task_interval + 2)

    # --------------------------------------------------------- event dari ZK
    def _on_state(self, state):
        if state == KazooState.CONNECTED:
            self.connected = True
        else:                                     # SUSPENDED atau LOST
            self.connected = False
            if not self.zombie:
                self._end_term("koneksi ZooKeeper %s" % state)
        self.wakeup.set()

    # ----------------------------------------------------------------- worker
    def _worker(self):
        while not self.shutdown.is_set():
            self.wakeup.wait()
            self.wakeup.clear()                   # clear SEBELUM evaluasi: event baru tidak hilang
            if self.shutdown.is_set():
                break
            if not self.connected:
                continue                          # CONNECTED akan membangunkan kita lagi
            try:
                self._evaluate()
            except KazooException as exc:
                self.log("evaluasi gagal (%s); mencoba lagi 1 detik" % type(exc).__name__)
                if not self.shutdown.wait(1.0):
                    self.wakeup.set()

    def _ensure_registered(self):
        if not self.zk.exists(self.node_path):
            try:
                self.zk.create(self.node_path, b"", ephemeral=True)
                self.log("mendaftar ulang %s (sesi sebelumnya hilang)" % self.node_path)
            except NodeExistsError:
                pass

    def _evaluate(self):
        self._ensure_registered()
        children = self.zk.get_children(ELECTION_PATH)
        leader = max(children, key=self.priority, default=None)   # Bully: ID terbesar menang
        if leader == self.node_name:
            if not self.is_leader:
                self._become_leader()
        else:
            if self.is_leader and not self.zombie:
                self._step_down("%s berprioritas lebih tinggi" % leader)
            if leader != self._last_leader:
                self.log("pemimpin saat ini: %s" % leader)
        self._last_leader = leader

    # --------------------------------------------------------------- jabatan
    def _bump_epoch(self):
        """Naikkan epoch dengan compare-and-set; kembalikan (epoch, version_znode)."""
        while True:
            data, stat = self.zk.get(EPOCH_PATH)
            new_epoch = int(data or b"0") + 1
            try:
                new_stat = self.zk.set(EPOCH_PATH, str(new_epoch).encode(), version=stat.version)
                return new_epoch, new_stat.version
            except BadVersionError:
                continue                          # ada yang menaikkan lebih dulu, baca ulang

    def _become_leader(self):
        epoch, token = self._bump_epoch()
        stop = threading.Event()                  # event BARU untuk masa jabatan ini
        with self._mu:
            self.epoch = epoch
            self._term_stop = stop
            self.is_leader = True
        self.log("SAYA PEMIMPIN (epoch %d, token versi %d)" % (epoch, token))
        t = threading.Thread(target=self._leader_loop, args=(epoch, token, stop),
                             name="leader-%s-e%d" % (self.node_id, epoch), daemon=True)
        self._leader_thread = t
        t.start()

    def _end_term(self, reason, term=None):
        """Akhiri masa jabatan. Tidak memblokir -> aman dipanggil dari callback kazoo."""
        with self._mu:
            if self._term_stop is None or self._term_stop.is_set():
                return False
            if term is not None and term is not self._term_stop:
                return False                      # yang diakhiri sudah masa jabatan lama
            self._term_stop.set()
            self.is_leader = False
            epoch = self.epoch
        self.log("masa jabatan epoch %s berakhir: %s" % (epoch, reason))
        return True

    def _step_down(self, reason):
        self._end_term(reason)
        t = self._leader_thread
        if t is not None and t is not threading.current_thread() and t.is_alive():
            t.join(timeout=self.task_interval + 2)

    def _guarded_write(self, epoch, token, seq):
        """Tulis hasil kerja HANYA bila epoch masih sama (dijaga ZooKeeper lewat transaksi)."""
        payload = json.dumps({"leader": self.node_id, "epoch": epoch, "seq": seq,
                              "ts": round(time.time(), 3)}).encode()
        txn = self.zk.transaction()
        txn.check(EPOCH_PATH, version=token)
        txn.set_data(WORK_PATH, payload)
        results = txn.commit()                    # operasi gagal TIDAK dilempar: ada di list
        return not any(isinstance(r, Exception) for r in results)

    def _leader_loop(self, epoch, token, stop):
        seq = 0
        while not stop.is_set() and not self.shutdown.is_set():
            seq += 1
            try:
                ok = self._guarded_write(epoch, token, seq)
            except KazooException as exc:
                self._end_term("tidak bisa memverifikasi epoch (%s)" % type(exc).__name__,
                               term=stop)
                self.wakeup.set()
                return
            if ok:
                self.log("tugas pemimpin #%d (epoch %d) ditulis" % (seq, epoch))
            else:
                self.rejected_writes += 1
                if self.zombie:
                    self.log("TULISAN DITOLAK ZooKeeper: epoch %d sudah usang "
                             "(fencing bekerja), total ditolak=%d" % (epoch, self.rejected_writes))
                else:
                    self._end_term("di-fence: epoch %d sudah usang" % epoch, term=stop)
                    self.wakeup.set()             # evaluasi ulang: mungkin masih berhak memimpin
                    return
            stop.wait(self.task_interval)         # bukan sleep: bisa dibangunkan seketika


def main():
    ap = argparse.ArgumentParser(description="Leader election (Bully) + watch + fencing epoch")
    ap.add_argument("node_id", type=int)
    ap.add_argument("--hosts", default=ZK_HOSTS)
    ap.add_argument("--timeout", type=float, default=10.0,
                    help="session timeout ZooKeeper (detik); menentukan latensi deteksi kill -9")
    ap.add_argument("--interval", type=float, default=2.0, help="jeda tugas pemimpin (detik)")
    ap.add_argument("--zombie", action="store_true",
                    help="tiru proses yang terlambat sadar (hanya fencing yang melindungi)")
    args = ap.parse_args()

    zk = KazooClient(hosts=args.hosts, timeout=args.timeout)
    zk.start()
    election = LeaderElection(zk, args.node_id, task_interval=args.interval, zombie=args.zombie)
    try:
        election.start()
    except NodeExistsError:
        zk.stop()
        zk.close()
        sys.exit(1)

    try:
        while not election.shutdown.wait(1.0):    # wait berkala agar Ctrl+C responsif di Windows
            pass
    except KeyboardInterrupt:
        log(args.node_id, "Ctrl+C: mengakhiri proses")
    finally:
        election.stop()
        zk.stop()                                 # sesi ditutup rapi -> znode ephemeral langsung hilang
        zk.close()


if __name__ == "__main__":
    main()
