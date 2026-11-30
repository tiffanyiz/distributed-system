# Replikasi stok sinkron vs asinkron (Topik 5)

Beberapa node menyimpan salinan stok satu produk. Klien uji mengirim pembelian dan
membandingkan replikasi sinkron (`sync`) dengan asinkron (`async`).

**Percobaan ini terdiri atas tiga skenario: S1, S2, dan S3.**

## Skenario percobaan

| Kode | Skenario | Perintah uji | Konfigurasi | Yang diukur |
|---|---|---|---|---|
| S1 | Kondisi normal | `latency`, 30 pembelian berurutan | `sync`; `async` dengan `delay` 0; 0,5; 2 s | Latensi, stale read, waktu konvergen |
| S2 | Pesan antar-node terlambat (kondisi gagal) | `latency`, 30 pembelian berurutan | `sync` dan `async`; `netdelay` 0,05 dan 0,2 s | Latensi, waktu konvergen |
| S3 | Rebutan stok terakhir | `rush`: stok 20, 40 pembeli dalam 4 s | `sync`; `async` dengan `delay` 0; 0,1; 0,5; 1; 2; 5 s | Overselling |

Satu putaran berisi 15 konfigurasi (S1 = 4, S2 = 4, S3 = 7). Dengan 3 ulangan menjadi 45 uji.

S2 memiliki satu uji tambahan, yaitu `netdelay` 2,5 s yang melebihi batas tunggu replika
(2 s) pada mode `sync`.

- `--delay`: jeda sebelum node `async` mengirim pembelian ke node lain.
- `--netdelay`: simulasi keterlambatan pada setiap pesan antar-node.

Program juga memiliki perintah `failure` dan `audit` (gangguan jaringan atau node mati),
tetapi keduanya tidak termasuk dalam percobaan ini.

## Isi folder

| File atau folder | Fungsi |
|---|---|
| `stock_node.py` | Node penyimpan stok (satu di tiap laptop) |
| `buyers_test.py` | Klien uji: pembeli, pengukur waktu, rekap hasil |
| `nodes.json` | Alamat node untuk jaringan nyata |
| `nodes.local.json` | Alamat node untuk uji satu laptop |
| `requirements.txt` | Versi pustaka |
| `results/` | Hasil uji dari klien (dibuat otomatis) |
| `logs/` | Log tiap node (dibuat otomatis) |

## Cara menjalankan (Windows PowerShell)

Semua perintah dijalankan dari folder `stok_replikasi`. Contoh di bawah memakai `.venv`
di folder ini. Jika `.venv` berada di folder utama repositori, ganti
`.venv\Scripts\python.exe` dengan `..\..\.venv\Scripts\python.exe`.

### 1. Pasang pustaka (di setiap laptop)

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 2. Uji awal di satu laptop (tiga terminal)

Hanya untuk memastikan program berjalan. Hasilnya tidak dipakai di laporan.

```powershell
# terminal 1
.venv\Scripts\python.exe stock_node.py --id A --config nodes.local.json
# terminal 2
.venv\Scripts\python.exe stock_node.py --id B --config nodes.local.json
# terminal 3
.venv\Scripts\python.exe buyers_test.py --config nodes.local.json rush --mode async --delay 2
```

Hentikan node dengan Ctrl+C. Pindahkan `results/` dan `logs/` hasil uji awal agar tidak
tercampur dengan data percobaan.

### 3. Atur alamat node

Sambungkan semua laptop ke jaringan yang sama. Catat **IPv4 Address** adapter Wi-Fi
(perintah `ipconfig`), lalu isi `nodes.json`. Contoh untuk tiga laptop:

```json
{
  "primary": "A",
  "nodes": {
    "A": "http://192.168.1.10:5001",
    "B": "http://192.168.1.11:5001",
    "C": "http://192.168.1.12:5001"
  }
}
```

- Isi `nodes.json` harus sama di semua laptop.
- Daftarkan hanya node yang benar-benar dijalankan.
- Node membaca file ini saat dinyalakan. Setelah mengubahnya, nyalakan ulang semua node.
- Port boleh sama jika tiap node berada di laptop berbeda.

### 4. Buka port di firewall (di setiap laptop)

PowerShell sebagai Administrator. Sesuaikan nomor port dengan `nodes.json`.

```powershell
New-NetFirewallRule -DisplayName "Stok Replikasi" -Direction Inbound -Protocol TCP -LocalPort 5001 -RemoteAddress LocalSubnet -Action Allow
```

Setelah percobaan selesai, hapus aturannya:

```powershell
Remove-NetFirewallRule -DisplayName "Stok Replikasi"
```

### 5. Jalankan node

```powershell
# laptop A
.venv\Scripts\python.exe stock_node.py --id A
# laptop B
.venv\Scripts\python.exe stock_node.py --id B
# laptop C (dan seterusnya, sesuai nodes.json)
.venv\Scripts\python.exe stock_node.py --id C
```

Biarkan terminal tetap terbuka sampai semua uji selesai.

### 6. Periksa koneksi (laptop A, terminal kedua)

```powershell
Test-NetConnection 192.168.1.11 -Port 5001
.venv\Scripts\python.exe buyers_test.py status
.venv\Scripts\python.exe buyers_test.py rush --mode sync
```

Ganti IP sesuai node yang diperiksa. Lanjutkan jika semua node `siap=True` dan uji `rush`
menunjukkan `berhasil` 20, `stok_habis` 20, `gagal` 0.

Baris hasil uji periksa ini ikut masuk ke `results/ringkasan.csv`. Pindahkan folder
`results/` sebelum mengambil data percobaan.

### 7. Jalankan S1 sampai S3

```powershell
.venv\Scripts\python.exe buyers_test.py matrix --repeat 3 --label hotspot
```

Satu perintah ini menjalankan S1, S2, dan S3, masing-masing untuk `sync` dan `async`.
`--label` adalah catatan bebas, misalnya jenis jaringan. Program berhenti sendiri dengan
pesan `Selesai. Rekap: ...` (sekitar 10-12 menit pada percobaan dengan 4 node).

Uji tambahan S2:

```powershell
.venv\Scripts\python.exe buyers_test.py latency --mode sync --netdelay 2.5 --n 10 --target A --label lebih-dari-timeout
```

Hasil yang diharapkan: 10 pembelian gagal, stok tetap utuh, dan semua node konsisten.

### Menjalankan satu konfigurasi (opsional)

```powershell
# S1
.venv\Scripts\python.exe buyers_test.py latency --mode sync --n 30
.venv\Scripts\python.exe buyers_test.py latency --mode async --delay 0.5 --n 30
# S2
.venv\Scripts\python.exe buyers_test.py latency --mode sync --netdelay 0.2 --n 30
.venv\Scripts\python.exe buyers_test.py latency --mode async --netdelay 0.2 --n 30
# S3 (seed 42, 43, 44 dipakai pada ulangan 1, 2, 3)
.venv\Scripts\python.exe buyers_test.py rush --mode sync --stock 20 --buyers 40 --spread 4 --seed 42
.venv\Scripts\python.exe buyers_test.py rush --mode async --delay 1 --stock 20 --buyers 40 --spread 4 --seed 42
```

Opsi `--config` dan `--url` ditulis sebelum nama perintah.
Bantuan: `.venv\Scripts\python.exe buyers_test.py <perintah> -h`.

## Hasil

`results/ringkasan.csv` berisi satu baris per uji. Baris baru ditambahkan di bawah (tidak
menimpa), jadi tutup file ini di Excel sebelum menjalankan uji. File `latency_*.csv` dan
`rush_*.csv` berisi rincian tiap pembelian.

| Kolom | Arti |
|---|---|
| `skenario`, `label` | Jenis uji (`latency` untuk S1 dan S2, `rush` untuk S3) dan catatan |
| `mode`, `delay_s`, `netdelay_s` | Konfigurasi uji |
| `berhasil`, `stok_habis`, `gagal` | Jumlah pembelian menurut jawabannya |
| `lat_primary_ms`, `lat_nonprimary_ms` | Latensi rata-rata pembelian berhasil ke primary dan node lain |
| `stale_persen` | Pembelian yang belum ada di semua node tepat setelah dikonfirmasi |
| `konvergen_mean_ms` | Waktu dari konfirmasi sampai semua node memiliki pembelian |
| `oversell` | Pembelian dikonfirmasi dikurangi stok awal (minimal 0) |
| `konsisten` | Data semua node sama pada akhir uji |

Di `ringkasan.csv`, S1 dan S2 sama-sama tercatat sebagai `latency`. S2 dikenali dari
`netdelay_s` yang lebih dari 0.

### Data yang sudah diambil (30 November 2026)

- S1 sampai S3: 45 uji (3 ulangan), node A, B, C, D, label `hotspot`.
- Uji tambahan S2: 1 uji, label `lebih-dari-timeout`.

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
