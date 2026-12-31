# GudangKu — Sistem Inventory Multi-Gedung

Starter aplikasi inventory berbasis FastAPI + Turso Cloud + Vercel. Antarmuka menggunakan HTML/CSS/JavaScript statis yang disajikan oleh FastAPI.

## Fitur saat ini
- Login berbasis JWT; akun admin pertama dibuat dari environment variables.
- Master gedung dan barang (admin).
- Saldo stok per kombinasi gedung dan barang.
- Transaksi barang masuk, barang keluar, dan transfer antar-gedung.
- Validasi stok cukup untuk barang keluar/transfer.
- Riwayat pergerakan stok dan dashboard ringkas.
- Tabel database dibuat otomatis saat aplikasi startup.

## 1. Buat database Turso

Buat database Turso Cloud dan ambil URL serta auth token dari dashboard/CLI. Pastikan database menggunakan Turso Database (bukan database libSQL lama yang tidak kompatibel dengan driver `turso_serverless`).

## 2. Environment variables

Salin `.env.example` menjadi `.env` untuk lokal, lalu isi:

- `TURSO_DATABASE_URL`
- `TURSO_AUTH_TOKEN`
- `JWT_SECRET` — gunakan string acak kuat minimal 32 karakter.
- `ADMIN_USERNAME`
- `ADMIN_PASSWORD` — gunakan password unik yang kuat.

Jangan commit `.env` atau token ke GitHub.

## 3. Jalankan lokal

```bash
python -m venv .venv
# Windows PowerShell: .venv\Scripts\Activate.ps1
# macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Buka `http://127.0.0.1:8000`. Dokumentasi API tersedia di `/docs`.

## 4. Upload ke GitHub

```bash
git init
git add .
git commit -m "Initial inventory system"
git branch -M main
git remote add origin https://github.com/USERNAME/NAMA-REPO.git
git push -u origin main
```

## 5. Deploy ke Vercel

1. Import repository GitHub ke Vercel.
2. Gunakan root directory repository (jangan pilih subfolder).
3. Tambahkan environment variables di Project Settings → Environment Variables untuk Production dan Preview sesuai kebutuhan.
4. Isi `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `JWT_SECRET`, `ADMIN_USERNAME`, dan `ADMIN_PASSWORD`.
5. Deploy. Vercel mendeteksi FastAPI dari `requirements.txt` dan `app/main.py`.
6. Uji `/api/health`, lalu login pada halaman utama.

## Catatan desain dan batasan sebelum production

Ini adalah starter yang bisa dijalankan dan dikembangkan, bukan sertifikasi production atau audit keamanan. Sebelum dipakai untuk operasional penting:

- Tambahkan manajemen user/role lengkap, reset password, rate limiting, dan audit log perubahan master data.
- Tambahkan pagination server-side, filter tanggal, ekspor laporan, dan validasi input lanjutan.
- Uji transaksi serentak pada jenis database/plan Turso yang dipilih. Jangan menganggap `BEGIN IMMEDIATE` dan tingkat isolasi identik pada semua engine/driver. Jika transaksi serentak gagal/konflik, implementasikan retry idempotent sesuai dokumentasi engine.
- Untuk operasi transfer, periksa perilaku transaksi atomik di lingkungan Turso aktual dan uji skenario dua petugas mengeluarkan stok bersamaan.
- Siapkan backup terjadwal dan uji restore. Jangan jadikan paket gratis satu-satunya salinan data.
- Buat akun admin dengan password kuat, rotasi `JWT_SECRET` secara terencana, gunakan HTTPS, dan jangan pernah mengirim token database ke browser.
- Tambahkan migration versioning sebelum perubahan schema berikutnya. Schema awal dibuat otomatis, tetapi perubahan schema ke depan sebaiknya melalui migration terkontrol.
- Uji batas durasi Vercel Functions, koneksi database, latency region, dan biaya ketika traffic meningkat.

## Struktur

```text
app/
  main.py             # FastAPI routes, auth, database schema & inventory logic
  static/
    index.html        # UI
    styles.css        # Styling
    app.js            # Frontend behavior
requirements.txt
vercel.json
.env.example
```
