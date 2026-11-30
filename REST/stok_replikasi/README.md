# Replikasi stok sinkron vs asinkron (Topik 5)

| File | Fungsi |
|---|---|
| `stock_node.py` | Node penyimpan stok (jalankan satu di tiap laptop) |
| `buyers_test.py` | Klien uji: pembeli, pengukur waktu, gangguan, audit |
| `nodes.json` | Alamat node untuk jaringan nyata (ganti IP-nya) |
| `nodes.local.json` | Alamat node untuk uji satu laptop |

Hasil ditulis ke `results/` (klien) dan `logs/` (node).

## Pasang (Windows PowerShell, di kedua laptop)

```
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Uji satu laptop (tiga terminal)

```
.venv\Scripts\python.exe stock_node.py --id A --config nodes.local.json
.venv\Scripts\python.exe stock_node.py --id B --config nodes.local.json
.venv\Scripts\python.exe buyers_test.py --config nodes.local.json rush --mode async --delay 2
```

## Dua laptop

Isi IP kedua laptop di `nodes.json` (file harus sama di keduanya), lalu:

```
# Laptop A
.venv\Scripts\python.exe stock_node.py --id A
# Laptop B
.venv\Scripts\python.exe stock_node.py --id B
# Laptop A, terminal kedua
.venv\Scripts\python.exe buyers_test.py status
.venv\Scripts\python.exe buyers_test.py matrix --repeat 3 --label hotspot
```

Opsi `--config` dan `--url` ditulis sebelum nama perintah.
Bantuan: `buyers_test.py <perintah> -h`.

## Rancangan singkat

- Operasi pembelian punya ID unik; stok = stok awal - jumlah operasi berstatus `ok`.
- `sync`: primary memutuskan, mengirim ke replika, dan menunggu balasan. Gagal berarti
  operasi dibatalkan (`aborted`) dan pembatalan dikirim ulang sampai diterima.
  Ini bukan two-phase commit.
- `async`: node memutuskan dari stok lokal, lalu mengirim ke replika setelah `--delay`.
- Data hanya di memori. Node yang dinyalakan ulang menyalin data dari replika dulu.
- Tidak ada autentikasi. Pakai hanya di jaringan tepercaya.

## Sumber

- Flask dan requests (lihat `requirements.txt`).
- Kode ditulis dengan bantuan asisten AI (Claude). Kelompok perlu menyebutkan hal ini di
  laporan dan menjelaskan bagian yang ditulis atau diubah sendiri.
