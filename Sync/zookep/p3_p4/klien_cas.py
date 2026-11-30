#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
P4 - Pengganti klien1.py / klien2.py tanpa lock (optimistic concurrency).

Padanan skenario LAM:
    Client A (klien1):  python klien_cas.py --name A --amount 500  --think 20
    Client B (klien2):  python klien_cas.py --name B --amount -300 --think 0

Jalankan A dulu, lalu B segera (< 20 detik). B selesai duluan dan menaikkan versi /balance;
A menulis dengan versi lama -> BENTROK -> A membaca ulang (700) -> hasil akhir 1200.
Tanpa CAS (--no-cas) skenario yang sama menghasilkan lost update (1500) -> padanan Skenario 3D.

    python klien_cas.py --reset        # set /balance = 1000 (pengganti `set /balance 1000`)
"""
import argparse
import time

from kazoo.client import KazooClient

from cas_balance import cas_modify

BALANCE = "/balance"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--hosts", default="127.0.0.1:2181")
    ap.add_argument("--name", default="A")
    ap.add_argument("--amount", type=int, default=500)
    ap.add_argument("--think", type=float, default=0.0, help="detik antara baca dan tulis")
    ap.add_argument("--no-cas", action="store_true", help="tanpa lock dan tanpa CAS (lost update)")
    ap.add_argument("--reset", action="store_true", help="set /balance=1000 lalu keluar")
    args = ap.parse_args()

    zk = KazooClient(hosts=args.hosts)
    zk.start()
    try:
        if args.reset:
            if zk.exists(BALANCE):
                zk.set(BALANCE, b"1000")
            else:
                zk.create(BALANCE, b"1000")
            print("Saldo di-reset ke 1000")
            return

        say = lambda m: print("Client %s %s" % (args.name, m), flush=True)
        t0 = time.perf_counter()
        if args.no_cas:
            data, _ = zk.get(BALANCE)
            current = int(data.decode())
            say("membaca saldo: %d" % current)
            time.sleep(args.think)
            zk.set(BALANCE, str(current + args.amount).encode())      # version=-1: tulis buta
            say("menulis saldo: %d (tanpa pengecekan versi)" % (current + args.amount))
        else:
            res = cas_modify(zk, BALANCE, args.amount, think=args.think, on_event=say)
            say("selesai: ok=%s percobaan=%d bentrok=%d" % (res["ok"], res["attempts"],
                                                           res["conflicts"]))
        print("Durasi: %.2f detik" % (time.perf_counter() - t0))
    finally:
        zk.stop()
        zk.close()


if __name__ == "__main__":
    main()
