# P3 & P4 - Leader election diperbaiki dan lock optimistik (ZooKeeper)

Folder ini TIDAK mengubah file aslimu. Semua file baru.

## Isi

| File | Fungsi |
|---|---|
| `election_fixed.py` | P3: election Bully + ChildrenWatch + epoch/fencing token + tahan sesi hilang |
| `cas_balance.py` | P4: fungsi `cas_modify` (compare-and-set pada `version` znode + retry + backoff) |
| `klien_cas.py` | P4: pengganti `klien1.py`/`klien2.py` tanpa lock; juga `--no-cas` dan `--reset` |
| `bench_p4.py` | P4: benchmark `none` vs `lock` vs `cas`, hasil ke `p4_results.csv` |
| `tests/` | Uji logika di atas ZooKeeper TIRUAN (lihat "Status verifikasi") |

Butuh `pip install kazoo` dan ZooKeeper aktif di `127.0.0.1:2181`.

## Temuan bug pada kode asli

| Berkas | Temuan | Status bukti |
|---|---|---|
| `election_node.py` | `stop_event` dipakai bersama oleh `leader_task` dan `periodic_check`. Saat turun jabatan, `stop_event.set()` mematikan thread pengecekan selamanya. Node itu tidak pernah memimpin lagi; bila node pemimpin mati, cluster tanpa pemimpin. | Direproduksi dengan kode aslimu (`tests/test_original_bug.py`) |
| `election_node.py` | Exception (mis. `ConnectionLoss`) di `periodic_check` mematikan thread tanpa pesan. Tidak ada listener sesi, znode ephemeral tidak didaftarkan ulang. | Terlihat di traceback uji; sisanya dari pembacaan kode |
| `election_node.py` | Polling 5 dtk + tanpa fencing: jendela dua pemimpin bisa selama interval polling ditambah session timeout. | Analisis kode |
| `node_election.py` | `leader_task` berisi `while True` tanpa kondisi henti; `except KeyboardInterrupt` di thread tak pernah terpicu (hanya thread utama yang menerimanya). Setelah Ctrl+C sesi ditutup tetapi thread non-daemon tetap mencetak "Melakukan tugas pemimpin..." dan proses tidak bisa keluar: dua pemimpin. | Analisis kode (belum dijalankan) |
| `node_election.py` | `ChildrenWatch` mencetak "Current leaders" padahal isinya semua kontestan. | Analisis kode |
| `klien1.py`/`klien2.py` | `finally: lock.release()` setelah gagal acquire TIDAK berbahaya di kazoo 2.11: `release()` mengembalikan `False` bila lock tidak dipegang. Tetap pola yang jelek. Lock tidak dilengkapi fencing pada `zk.set`. | Dibaca dari sumber kazoo 2.11 |

## P3 - menjalankan

```
python election_fixed.py 1        # terminal 1
python election_fixed.py 2        # terminal 2
python election_fixed.py 3        # terminal 3
```
Opsi: `--timeout 10` (session timeout), `--interval 2` (jeda tugas pemimpin), `--zombie`.
Di zkCli: `ls /leader_election_priority`, `get /leader_epoch`, `get /leader_work`.

| Skenario | Langkah | Yang diharapkan | Catat |
|---|---|---|---|
| S1 | Jalankan 1, 2, 3 | Node 3 memimpin; epoch naik tiap pergantian | siapa pemimpin, nilai epoch |
| S2 | Ctrl+C pada node 3 | Node 2 memimpin dalam hitungan milidetik (ephemeral hilang saat sesi ditutup rapi) | selisih timestamp log |
| S3 | Matikan paksa pemimpin: `taskkill /F /PID <pid>` (Linux/mac: `kill -9`) | Node 2 memimpin setelah kira-kira session timeout (default 10 dtk; server membatasi ke 2x s.d. 20x tickTime) | selisih timestamp log |
| S4 | Jalankan node 3 lagi, lalu matikan lagi | Node 2 turun saat 3 kembali, dan memimpin LAGI saat 3 mati (kode asli gagal di sini) | log kedua node |
| S5 | `python election_fixed.py 2 --zombie`, lalu `python election_fixed.py 3` | Node 2 tetap merasa pemimpin tetapi muncul "TULISAN DITOLAK ZooKeeper"; `get /leader_work` selalu milik node 3 | jumlah penolakan, isi `/leader_work` |
| S6 | Partisi sungguhan: bekukan proses pemimpin lebih lama dari timeout, lalu lanjutkan. Linux/mac: `kill -STOP <pid>` lalu `kill -CONT <pid>`. Windows: Resource Monitor > CPU > klik kanan proses python > Suspend Process / Resume (atau `pssuspend`) | Pemimpin baru terpilih; yang dilanjutkan berhenti memimpin atau tulisannya ditolak | urutan log |

## P4 - menjalankan

```
python klien_cas.py --reset
python klien_cas.py --name A --amount 500 --think 20        # terminal 1
python klien_cas.py --name B --amount -300 --think 0        # terminal 2, dalam < 20 dtk
```
Harapan: B selesai dulu (700), A bentrok sekali, membaca ulang, hasil akhir 1200.
Pembanding tanpa kontrol (padanan 3D): tambahkan `--no-cas` pada kedua klien, hasil 1500 atau 700 (lost update).

Benchmark:
```
python bench_p4.py --workers 1 2 4 8 --ops 50 --think-ms 0 10 --repeat 3
```
Kolom penting: `lost_updates`, `throughput_ops_s`, `conflict_rate_pct`, `lat_p50_ms`, `lat_p95_ms`.
Hipotesis untuk diuji (BUKAN hasil): `none` kehilangan update makin banyak saat worker bertambah; `lock` selalu benar tetapi throughput datar karena serialisasi; `cas` selalu benar, dengan tingkat bentrok naik terhadap jumlah worker dan nilai `think`.

## Status verifikasi

- Tidak ada ZooKeeper asli di lingkungan tempat kode ini ditulis (unduhan diblokir). Logika diuji di atas ZooKeeper tiruan dalam memori (`tests/fake_zk.py`): semua uji lulus (failover, regresi bug, fencing zombie, partisi + sesi hilang, ID ganda, CAS, max_retries).
- Semantik kazoo yang dipakai (hasil transaksi gagal berupa objek exception di list, `set()` mengembalikan stat berversi, `Lock.release()` aman) dicek langsung pada sumber kazoo 2.11.
- BELUM diuji pada ZooKeeper sungguhan, dan S6 belum pernah dijalankan. Angka benchmark untuk laporan harus berasal dari jalananmu sendiri; jangan memakai angka dari ZooKeeper tiruan.
