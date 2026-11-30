# -*- coding: utf-8 -*-
"""
P4 - Kontrol konkurensi OPTIMISTIK untuk saldo di znode (compare-and-set).

Ide: tidak ada lock. Baca (data, version) -> hitung -> tulis dengan syarat
`set(path, data, version=<version yang tadi dibaca>)`. Bila ada klien lain yang menulis di
sela-sela, znode sudah punya version baru dan ZooKeeper menolak dengan BadVersionError.
Klien lalu membaca ulang dan mengulang (retry) dengan backoff acak.

Jaminan: tidak ada lost update. Biaya: kerja yang sudah dihitung dibuang saat bentrok
(wasted work), dan klien bisa kelaparan bila tingkat bentrok sangat tinggi.
"""
import random
import time

from kazoo.exceptions import BadVersionError


def cas_modify(zk, path, amount, think=0.0, max_retries=1000,
               base_backoff=0.002, max_backoff=0.1, on_event=None):
    """Tambahkan `amount` ke integer di `path` secara atomik (CAS + retry).

    think      : detik "pekerjaan" antara membaca dan menulis (mirip sleep(20) di klien1.py).
    on_event   : callback(str) untuk mencetak jalannya proses (opsional).
    return     : dict(ok, attempts, conflicts, new_value)
    """
    say = on_event or (lambda msg: None)
    attempts = 0
    while True:
        attempts += 1
        data, stat = zk.get(path)
        current = int(data.decode("utf-8"))
        say("percobaan %d: membaca saldo %d (versi znode %d)" % (attempts, current, stat.version))
        if think:
            time.sleep(think)
        new_value = current + amount
        try:
            zk.set(path, str(new_value).encode("utf-8"), version=stat.version)
        except BadVersionError:
            say("BENTROK: versi %d sudah usang, ada yang menulis lebih dulu" % stat.version)
            if attempts > max_retries:
                return {"ok": False, "attempts": attempts, "conflicts": attempts,
                        "new_value": None}
            # full-jitter exponential backoff: mencegah klien bentrok serempak terus-menerus
            ceiling = min(max_backoff, base_backoff * (2 ** min(attempts, 10)))
            time.sleep(random.uniform(0, ceiling))
            continue
        say("BERHASIL: saldo -> %d (menulis dengan versi %d)" % (new_value, stat.version))
        return {"ok": True, "attempts": attempts, "conflicts": attempts - 1,
                "new_value": new_value}
