# Sistem Presensi dan Payroll Pratama Laundry

Aplikasi web untuk mengelola kepegawaian, presensi, pengajuan izin dan lembur, serta payroll
UMKM Pratama Laundry. Dibuat untuk tugas proyek kelompok mata kuliah Analisis dan Perancangan
Sistem Informasi (APSI), Universitas Esa Unggul Jakarta.

Anggota kelompok A: Gilberth Bong, Nino Silvester Woy, Muhammad Qodri Azizi

## Fitur

**Karyawan**
- Presensi masuk dan pulang dengan jam server (status Hadir atau Terlambat otomatis)
- Melihat jadwal shift 14 hari ke depan
- Pengajuan izin, sakit, cuti (dengan pengecekan bentrok dan kuota cuti) dan lembur
- Melihat dan mengunduh slip gaji (PDF) setelah payroll Final

**Manajer**
- Dashboard kehadiran harian
- Menyusun dan menerbitkan jadwal shift mingguan, serta mengubah jadwal terbit dengan alasan
- Verifikasi pengajuan izin, sakit, cuti, dan lembur
- Koreksi presensi dan input presensi manual, selalu dengan alasan
- Input capaian kerja harian untuk komisi
- Kelola karyawan (tambah, ubah tarif, reset password, nonaktifkan)
- Menghitung payroll dan mengajukannya ke Owner

**Owner**
- Dashboard ringkasan
- Verifikasi payroll (setujui menjadi Final atau kembalikan dengan catatan)
- Membuka kembali payroll Final dengan alasan

**Semua peran yang berwenang:** audit log hanya-baca untuk Manajer dan Owner.

## Aturan bisnis utama

- Akun terkunci 15 menit setelah 5 kali gagal login
- Presensi masuk dibuka 30 menit sebelum shift; terlambat bila melewati jam mulai shift
- Potongan keterlambatan berlaku untuk keterlambatan lebih dari 15 menit
- Payroll berstatus Draft, Menunggu Verifikasi, lalu Final; data presensi dan capaian periode yang
  sudah Final terkunci
- Perubahan data penting dicatat di audit log

## Teknologi

Python 3 dan Django, SQLite, ReportLab (pembuat PDF).

## Cara menjalankan

1. Pasang Python 3.10 atau lebih baru.
2. Unduh proyek ini, lalu buka terminal di folder yang berisi `manage.py`.
3. Pasang kebutuhan dan siapkan database:

```
pip install -r requirements.txt
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

4. Buka `http://127.0.0.1:8000/admin/`, login dengan superuser tadi, lalu buat data awal:
   - Pengguna dengan peran `manajer` dan `owner`
   - Satu Shift (misalnya Pagi 08:00 sampai 16:00)
5. Login di `http://127.0.0.1:8000/login/` sebagai Manajer, tambahkan karyawan lewat menu Karyawan,
   susun dan terbitkan jadwal lewat menu Jadwal.

## Struktur singkat

- `kepegawaian/models.py`: kelas domain (Pengguna, Karyawan, Presensi, Payroll, SlipGaji, dan lainnya)
- `kepegawaian/views.py`: logika halaman dan alur use case
- `kepegawaian/templates/kepegawaian/`: tampilan
- `kepegawaian/urls.py`: pemetaan alamat

## Catatan

Ini prototipe untuk keperluan perkuliahan. Nominal potongan keterlambatan (Rp10.000) dan kuota cuti
(12 hari) adalah angka simulasi. Belum dicakup: laporan dan ekspor, serta pengumuman jadwal.