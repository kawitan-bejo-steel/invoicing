# Kawitan Bejo Steel Invoicing

Dashboard FastAPI dengan SQLite untuk membuat invoice, mengunduh PDF A5 landscape, melihat History, dan mengelola pelanggan lewat CRM. PDF menggunakan template LaTeX di `templates/` dan logo di `assets/`.

## Menjalankan dengan Docker

Jalankan perintah dari folder `kbs-invoicing`. Salin `.env.example` menjadi `.env` dan isi kredensial dashboard. Gunakan sandi unik dengan karakter ASCII.

```dotenv
INVOICE_USERNAME=admin
INVOICE_PASSWORD=ganti-dengan-sandi-anda
INVOICE_LAST_NUMBER=2319
```

```console
docker compose up -d --build
```

Buka `http://127.0.0.1:8000`. Untuk akses dari luar server, arahkan reverse proxy HTTPS ke `127.0.0.1:8000`. Dashboard dan API menggunakan HTTP Basic. Docker Compose mewajibkan sandi dan memasang port aplikasi pada alamat loopback server.

Volume Docker `invoices` menyimpan database SQLite termasuk berkas PDF sebagai BLOB. Untuk membuat cadangan, hentikan aplikasi sebelum menyalin volume, atau gunakan fasilitas backup SQLite yang bisa berjalan saat database aktif.

### Menjalankan tanpa Docker

Pasang Python 3.11+ dan distribusi TeX yang menyediakan `pdflatex`, paket LaTeX standar, dan font Helvetica. Pastikan `pdflatex` sudah bisa dipanggil dari terminal.

```console
python -m pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

Secara lokal, database dibuat di `data/invoices.sqlite3`. Atur `INVOICE_DB` untuk memakai lokasi lain. Tanpa `INVOICE_PASSWORD`, akses lokal berjalan tanpa login.

## Alur

- **Create Invoice** menerima pembeli manual atau pelanggan CRM. Tanggal default mengikuti Asia/Jakarta dan PPN default 0%. Harga satuan dalam rupiah bulat. Jumlah barang dapat memakai hingga tiga desimal. Nilai tiap baris dan PPN dibulatkan ke rupiah terdekat, dengan pecahan setengah dibulatkan naik. Template satu halaman menerima hingga empat jenis barang per invoice.
- **History** bisa dicari berdasarkan pembeli, nomor, dan rentang tanggal. PDF diunduh dari arsip SQLite. Riwayat mulai dari invoice yang dibuat lewat aplikasi. Arsip PDF lama tetap berada di folder proyek.
- **CRM** mendukung tambah, lihat, ubah, dan arsipkan pelanggan. Invoice menyimpan salinan nama dan alamat saat dibuat, serta ID pelanggan untuk transaksi CRM.

Nomor invoice memakai format `KBS MM.YY.NNNN` dan mengikuti tanggal invoice. Urutan berlanjut lintas bulan dan tahun. Untuk database baru, nilai `INVOICE_LAST_NUMBER=2319` berarti nomor pertama berakhir `2320`. Jika masih membuat invoice secara manual di luar aplikasi, sesuaikan nomor awal sebelum mulai menggunakan dashboard.

## API

| Metode | Endpoint | Hasil |
| --- | --- | --- |
| POST | `/api/invoices/pdf` | Membuat invoice dan mengembalikan `application/pdf` |
| GET | `/api/invoices` | Riwayat dengan filter `q`, `start`, `end`, `limit`, `offset` |
| GET | `/api/invoices/{id}/pdf` | Membuka PDF yang tersimpan |
| GET, POST | `/api/customers` | Daftar atau tambah pelanggan |
| GET, PUT, DELETE | `/api/customers/{id}` | Detail, ubah, atau arsipkan pelanggan |
| GET | `/openapi.json` | Skema OpenAPI |
| GET | `/health` | Status HTTP aplikasi |

Contoh body untuk `POST /api/invoices/pdf` dengan header `Content-Type: application/json` dan `Idempotency-Key: dewi-utari-contoh-001`.

```json
{
  "date": "2026-12-15",
  "buyer": {
    "name": "PENDIDIKAN ANAK USIA DINI KELOMPOK BERMAIN DEWI UTARI",
    "address": []
  },
  "items": [
    {"name": "Reng Baja Ringan", "quantity": 25, "unit": "pcs", "unit_price": 35000},
    {"name": "C-Canal", "quantity": 5, "unit": "pcs", "unit_price": 90000}
  ],
  "tax_rate": 11
}
```

Untuk pembeli dari CRM, kirim `"customer_id": 1` sebagai pengganti `buyer`. Untuk mencoba dari terminal, simpan contoh sebagai `invoice-request.json`.

```console
curl -u admin -X POST http://127.0.0.1:8000/api/invoices/pdf -H "Content-Type: application/json" -H "Idempotency-Key: dewi-utari-contoh-001" --data-binary @invoice-request.json --fail --output invoice.pdf
```

Gunakan kunci unik per invoice baru. Jika koneksi terputus atau server mengembalikan 503 saat render PDF, kirim ulang data dengan kunci yang sama. Nomor yang sudah dicadangkan akan dipakai kembali. Transaksi masuk History setelah PDF berhasil tersimpan. Kunci yang sama dengan data berbeda menghasilkan HTTP 409.
