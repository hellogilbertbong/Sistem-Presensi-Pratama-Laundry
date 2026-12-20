from datetime import timedelta
import math

from django.contrib.auth.models import AbstractUser
from decimal import Decimal

from django.db import models, transaction
from django.utils import timezone
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

# Konstanta aturan bisnis (NFR-001)
MAKS_PERCOBAAN_LOGIN = 5
DURASI_KUNCI_MENIT = 15


class Peran(models.TextChoices):
    OWNER = 'owner', 'Owner'
    MANAJER = 'manajer', 'Manajer'
    KARYAWAN = 'karyawan', 'Karyawan'
    KIOSK = 'kiosk', 'Perangkat Kiosk'


class StatusKerja(models.TextChoices):
    TETAP = 'tetap', 'Tetap'
    HARIAN = 'harian', 'Harian'


class Pengguna(AbstractUser):
    """Kelas Pengguna. Status Aktif/Nonaktif memakai is_active bawaan Django,
    status Terkunci ditentukan oleh terkunci_sampai."""
    peran = models.CharField(max_length=10, choices=Peran.choices, default=Peran.KARYAWAN)
    percobaan_gagal = models.PositiveSmallIntegerField(default=0)
    terkunci_sampai = models.DateTimeField(null=True, blank=True)

    @property
    def sedang_terkunci(self):
        return self.terkunci_sampai is not None and self.terkunci_sampai > timezone.now()

    def tambah_percobaan_gagal(self):
        self.percobaan_gagal += 1
        if self.percobaan_gagal >= MAKS_PERCOBAAN_LOGIN:
            self.kunci_akun()
        else:
            self.save(update_fields=['percobaan_gagal'])

    def kunci_akun(self, menit=DURASI_KUNCI_MENIT):
        self.terkunci_sampai = timezone.now() + timedelta(minutes=menit)
        self.percobaan_gagal = 0
        self.save(update_fields=['terkunci_sampai', 'percobaan_gagal'])

    def reset_percobaan_gagal(self):
        self.percobaan_gagal = 0
        self.terkunci_sampai = None
        self.save(update_fields=['percobaan_gagal', 'terkunci_sampai'])


class Karyawan(models.Model):
    nip = models.CharField(max_length=20, unique=True)
    pengguna = models.OneToOneField(Pengguna, on_delete=models.PROTECT, related_name='karyawan')
    nama = models.CharField(max_length=100)
    alamat = models.TextField(blank=True)
    no_kontak = models.CharField(max_length=20, blank=True)
    jabatan = models.CharField(max_length=50)
    status_kerja = models.CharField(max_length=10, choices=StatusKerja.choices)
    gaji_pokok = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    tarif_per_jam = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tarif_komisi = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tarif_lembur = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    kuota_cuti_tahunan = models.PositiveSmallIntegerField(default=12)
    tanggal_masuk = models.DateField()
    status_aktif = models.BooleanField(default=True)

    class Meta:
        ordering = ['nip']

    def __str__(self):
        return f'{self.nip} - {self.nama}'

    def nonaktifkan(self):
        """Karyawan tidak dihapus permanen agar riwayat presensi tetap ada."""
        self.status_aktif = False
        self.save(update_fields=['status_aktif'])
        self.pengguna.is_active = False
        self.pengguna.save(update_fields=['is_active'])
    
    @classmethod
    def daftarkan(cls, username, password, data):
        """Buat akun Pengguna (peran Karyawan) dan data Karyawan sekaligus (UC-02)."""
        if not username:
            raise ValueError('Username wajib diisi.')
        if Pengguna.objects.filter(username=username).exists():
            raise ValueError('Username sudah dipakai.')
        if cls.objects.filter(nip=data['nip']).exists():
            raise ValueError('NIP sudah terdaftar.')
        try:
            validate_password(password)
        except ValidationError as galat:
            raise ValueError(' '.join(galat.messages))
        akun = Pengguna.objects.create_user(username=username, password=password,
                                            peran=Peran.KARYAWAN)
        return cls.objects.create(pengguna=akun, **data)

    def ubah_data(self, data):
        for kolom, nilai in data.items():
            setattr(self, kolom, nilai)
        self.save()

    def hitung_sisa_cuti(self):
        """Kuota cuti tahunan hanya untuk karyawan tetap (UC-06 A2)."""
        if self.status_kerja != StatusKerja.TETAP:
            return 0
        tahun = timezone.localdate().year
        terpakai = sum(
            p.jumlah_hari
            for p in self.pengajuan.filter(jenis='cuti', status='disetujui',
                                           tanggal_mulai__year=tahun)
        )
        return self.kuota_cuti_tahunan - terpakai    

# Konstanta aturan bisnis (UC-03)
JENDELA_PRESENSI_MENIT = 30
BATAS_TERLAMBAT_MENIT = 15


def _menit(jam):
    """Ubah objek time menjadi jumlah menit sejak 00:00."""
    return jam.hour * 60 + jam.minute


class StatusJadwal(models.TextChoices):
    DRAFT = 'draft', 'Draft'
    TERBIT = 'terbit', 'Terbit'


class StatusKehadiran(models.TextChoices):
    HADIR = 'hadir', 'Hadir'
    TERLAMBAT = 'terlambat', 'Terlambat'
    IZIN = 'izin', 'Izin'
    SAKIT = 'sakit', 'Sakit'
    CUTI = 'cuti', 'Cuti'
    BELUM_LENGKAP = 'belum_lengkap', 'Belum Lengkap'


class Shift(models.Model):
    nama_shift = models.CharField(max_length=50)
    jam_mulai = models.TimeField()
    jam_selesai = models.TimeField()

    def __str__(self):
        return f'{self.nama_shift} ({self.jam_mulai:%H:%M}-{self.jam_selesai:%H:%M})'

    def hitung_durasi(self):
        """Durasi shift dalam menit."""
        return _menit(self.jam_selesai) - _menit(self.jam_mulai)


class JadwalShift(models.Model):
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='jadwal')
    shift = models.ForeignKey(Shift, on_delete=models.PROTECT, related_name='jadwal')
    tanggal = models.DateField()
    status_jadwal = models.CharField(max_length=10, choices=StatusJadwal.choices,
                                     default=StatusJadwal.DRAFT)

    class Meta:
        ordering = ['tanggal', 'karyawan']
        constraints = [
            models.UniqueConstraint(fields=['karyawan', 'tanggal'], name='satu_shift_per_hari'),
        ]

    def __str__(self):
        return f'{self.karyawan.nama} - {self.tanggal} - {self.shift.nama_shift}'

    def cek_bentrok(self):
        """True bila karyawan sudah punya jadwal lain pada tanggal yang sama."""
        return (JadwalShift.objects
                .filter(karyawan=self.karyawan, tanggal=self.tanggal)
                .exclude(pk=self.pk)
                .exists())

    def terbitkan(self):
        self.status_jadwal = StatusJadwal.TERBIT
        self.save(update_fields=['status_jadwal'])

    @classmethod
    def susun(cls, karyawan, tanggal, shift):
        """Atur shift pada satu tanggal. Jadwal yang sudah Terbit tidak boleh diubah di sini."""
        jadwal = cls.objects.filter(karyawan=karyawan, tanggal=tanggal).first()
        if jadwal is None:
            return cls.objects.create(karyawan=karyawan, tanggal=tanggal, shift=shift), 'dibuat'
        if jadwal.status_jadwal == StatusJadwal.TERBIT:
            raise ValueError('Jadwal sudah terbit. Gunakan "Ubah jadwal terbit" dengan alasan.')
        if jadwal.shift_id == shift.pk:
            return jadwal, 'tetap'
        jadwal.shift = shift
        jadwal.save(update_fields=['shift'])
        return jadwal, 'diubah'

    @classmethod
    def kosongkan(cls, karyawan, tanggal):
        """Hapus jadwal Draft (jadi libur). Mengembalikan True bila ada yang dihapus."""
        jumlah, _ = cls.objects.filter(karyawan=karyawan, tanggal=tanggal,
                                       status_jadwal=StatusJadwal.DRAFT).delete()
        return jumlah > 0

    @classmethod
    def terbitkan_minggu(cls, senin):
        return cls.objects.filter(
            tanggal__range=(senin, senin + timedelta(days=6)),
            status_jadwal=StatusJadwal.DRAFT,
        ).update(status_jadwal=StatusJadwal.TERBIT)

    def ubah_terbit(self, shift_baru, alasan):
        """Ubah jadwal yang sudah Terbit (UC-04), wajib beralasan dan dicatat di audit log."""
        if self.status_jadwal != StatusJadwal.TERBIT:
            raise ValueError('Hanya jadwal berstatus Terbit yang diubah lewat fitur ini.')
        if not alasan:
            raise ValueError('Alasan perubahan wajib diisi.')
        if Presensi.objects.filter(jadwal=self, jam_masuk__isnull=False).exists():
            raise ValueError('Karyawan sudah presensi pada jadwal ini, tidak dapat diubah.')
        self.shift = shift_baru
        self.save(update_fields=['shift']) 

    @classmethod
    def cari_jadwal(cls, karyawan, tanggal):
        """Jadwal Terbit milik karyawan pada tanggal tertentu, atau None."""
        return cls.objects.filter(karyawan=karyawan, tanggal=tanggal,
                                  status_jadwal=StatusJadwal.TERBIT).first()


class Presensi(models.Model):
    jadwal = models.OneToOneField(JadwalShift, null=True, blank=True,
                                  on_delete=models.PROTECT, related_name='presensi')
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='presensi')
    tanggal = models.DateField()
    jam_masuk = models.TimeField(null=True, blank=True)
    jam_pulang = models.TimeField(null=True, blank=True)
    status_kehadiran = models.CharField(max_length=15, choices=StatusKehadiran.choices,
                                        blank=True)
    menit_terlambat = models.PositiveIntegerField(default=0)
    durasi_kerja_menit = models.PositiveIntegerField(default=0)
    foto_masuk = models.ImageField(upload_to='presensi/%Y/%m/', blank=True)
    foto_pulang = models.ImageField(upload_to='presensi/%Y/%m/', blank=True)

    class Meta:
        ordering = ['-tanggal', 'karyawan']
        constraints = [
            models.UniqueConstraint(fields=['karyawan', 'tanggal'], name='satu_presensi_per_hari'),
        ]

    def __str__(self):
        return f'{self.karyawan.nama} - {self.tanggal} - {self.get_status_kehadiran_display()}'

    def hitung_status(self, jam_mulai_shift):
        """Hadir bila masuk tidak lewat jam mulai shift, selain itu Terlambat."""
        if _menit(self.jam_masuk) <= _menit(jam_mulai_shift):
            self.status_kehadiran = StatusKehadiran.HADIR
            self.menit_terlambat = 0
        else:
            self.status_kehadiran = StatusKehadiran.TERLAMBAT
            self.menit_terlambat = _menit(self.jam_masuk) - _menit(jam_mulai_shift)

    def catat_masuk(self, jam_masuk, jam_mulai_shift):
        if self.jam_masuk is not None:
            raise ValueError('Presensi masuk sudah tercatat.')
        if _menit(jam_masuk) < _menit(jam_mulai_shift) - JENDELA_PRESENSI_MENIT:
            raise ValueError('Presensi belum dibuka.')
        self.jam_masuk = jam_masuk
        self.hitung_status(jam_mulai_shift)
        self.save()

    def hitung_durasi(self):
        if self.jam_masuk and self.jam_pulang:
            self.durasi_kerja_menit = _menit(self.jam_pulang) - _menit(self.jam_masuk)
        return self.durasi_kerja_menit

    def catat_pulang(self, jam_pulang):
        if self.jam_masuk is None:
            raise ValueError('Belum ada presensi masuk.')
        if self.jam_pulang is not None:
            raise ValueError('Presensi pulang sudah tercatat.')
        if _menit(jam_pulang) <= _menit(self.jam_masuk):
            raise ValueError('Jam pulang harus setelah jam masuk.')
        self.jam_pulang = jam_pulang
        self.hitung_durasi()
        self.save()

    def tandai_belum_lengkap(self):
        """Dipanggil sistem bila shift berakhir tanpa presensi pulang."""
        if self.jam_masuk and not self.jam_pulang:
            self.status_kehadiran = StatusKehadiran.BELUM_LENGKAP
            self.save(update_fields=['status_kehadiran'])
    
    @classmethod
    def tandai_kedaluwarsa(cls):
        """Presensi masuk tanpa pulang pada hari yang sudah lewat jadi Belum Lengkap (UC-03 A3)."""
        return (cls.objects
                .filter(jam_masuk__isnull=False, jam_pulang__isnull=True,
                        tanggal__lt=timezone.localdate())
                .exclude(status_kehadiran=StatusKehadiran.BELUM_LENGKAP)
                .update(status_kehadiran=StatusKehadiran.BELUM_LENGKAP))

    def koreksi(self, jam_masuk, jam_pulang, alasan):
        """Koreksi oleh Manajer (UC-17). Status dan durasi dihitung ulang."""
        if not alasan:
            raise ValueError('Alasan koreksi wajib diisi.')
        if Payroll.periode_terkunci(self.tanggal):
            raise ValueError('Payroll periode ini sudah Final, presensi terkunci.')
        if jam_pulang is not None and _menit(jam_pulang) <= _menit(jam_masuk):
            raise ValueError('Jam pulang harus setelah jam masuk.')
        jadwal = self.jadwal or JadwalShift.objects.filter(
            karyawan=self.karyawan, tanggal=self.tanggal).select_related('shift').first()
        if jadwal is None:
            raise ValueError('Tidak ada jadwal pada tanggal tersebut, jam mulai shift tidak diketahui.')
        self.jadwal = jadwal
        self.jam_masuk = jam_masuk
        self.jam_pulang = jam_pulang
        self.hitung_status(jadwal.shift.jam_mulai)
        self.durasi_kerja_menit = 0
        self.hitung_durasi()
        self.save()

    @classmethod
    def catat_manual(cls, karyawan, tanggal, jam_masuk, jam_pulang, alasan):
        """Tambah presensi untuk karyawan yang lupa presensi sama sekali."""
        if cls.objects.filter(karyawan=karyawan, tanggal=tanggal).exists():
            raise ValueError('Presensi pada tanggal itu sudah ada, gunakan koreksi.')
        presensi = cls(karyawan=karyawan, tanggal=tanggal)
        presensi.koreksi(jam_masuk, jam_pulang, alasan)
        return presensi

    @classmethod
    def tandai_status(cls, karyawan, tanggal, jenis):
        """Tandai tanggal sebagai Izin/Sakit/Cuti (dipanggil saat pengajuan disetujui)."""
        presensi, _ = cls.objects.get_or_create(karyawan=karyawan, tanggal=tanggal)
        presensi.status_kehadiran = jenis
        presensi.save()
        return presensi     

    @classmethod
    def total_jam_kerja(cls, karyawan, bulan, tahun):
        menit = cls.objects.filter(
            karyawan=karyawan, tanggal__year=tahun, tanggal__month=bulan,
            jam_pulang__isnull=False,
        ).aggregate(t=models.Sum('durasi_kerja_menit'))['t'] or 0
        return (Decimal(menit) / Decimal(60)).quantize(Decimal('0.01'))

    @classmethod
    def jumlah_terlambat_lebih_15(cls, karyawan, bulan, tahun):
        return cls.objects.filter(
            karyawan=karyawan, tanggal__year=tahun, tanggal__month=bulan,
            menit_terlambat__gt=BATAS_TERLAMBAT_MENIT,
        ).count()
       
class JenisPengajuan(models.TextChoices):
    IZIN = 'izin', 'Izin'
    SAKIT = 'sakit', 'Sakit'
    CUTI = 'cuti', 'Cuti'


class StatusPengajuan(models.TextChoices):
    DIAJUKAN = 'diajukan', 'Diajukan'
    DISETUJUI = 'disetujui', 'Disetujui'
    DITOLAK = 'ditolak', 'Ditolak'
    DIBATALKAN = 'dibatalkan', 'Dibatalkan'


class AuditLog(models.Model):
    """Jejak perubahan data penting. Hanya dicatat, tidak diubah atau dihapus (UC-15)."""
    waktu = models.DateTimeField(auto_now_add=True)
    pengguna = models.ForeignKey(Pengguna, null=True, on_delete=models.SET_NULL, related_name='+')
    aksi = models.CharField(max_length=30)
    objek = models.CharField(max_length=100)
    nilai_lama = models.TextField(blank=True)
    nilai_baru = models.TextField(blank=True)

    class Meta:
        ordering = ['-waktu']

    def __str__(self):
        return f'{self.waktu:%d/%m/%Y %H:%M} {self.aksi} {self.objek}'

    @classmethod
    def catat(cls, pengguna, aksi, objek, nilai_lama='', nilai_baru=''):
        return cls.objects.create(pengguna=pengguna, aksi=aksi, objek=objek,
                                  nilai_lama=nilai_lama, nilai_baru=nilai_baru)


class PengajuanIzin(models.Model):
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='pengajuan')
    jenis = models.CharField(max_length=10, choices=JenisPengajuan.choices)
    tanggal_mulai = models.DateField()
    tanggal_selesai = models.DateField()
    alasan = models.TextField()
    status = models.CharField(max_length=12, choices=StatusPengajuan.choices,
                              default=StatusPengajuan.DIAJUKAN)
    catatan_verifikasi = models.TextField(blank=True)
    diverifikasi_oleh = models.ForeignKey(Pengguna, null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='+')
    dibuat = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-dibuat']

    def __str__(self):
        return f'{self.karyawan.nama} - {self.get_jenis_display()} {self.tanggal_mulai}'

    @property
    def jumlah_hari(self):
        return (self.tanggal_selesai - self.tanggal_mulai).days + 1

    @classmethod
    def cek_bentrok(cls, karyawan, mulai, selesai):
        """True bila rentang tanggal beririsan dengan pengajuan Diajukan/Disetujui lain."""
        return cls.objects.filter(
            karyawan=karyawan,
            status__in=[StatusPengajuan.DIAJUKAN, StatusPengajuan.DISETUJUI],
            tanggal_mulai__lte=selesai, tanggal_selesai__gte=mulai,
        ).exists()

    @classmethod
    def ajukan(cls, karyawan, jenis, mulai, selesai, alasan):
        if jenis not in JenisPengajuan.values:
            raise ValueError('Jenis pengajuan tidak valid.')
        if selesai < mulai:
            raise ValueError('Tanggal selesai tidak boleh sebelum tanggal mulai.')
        if not alasan:
            raise ValueError('Alasan wajib diisi.')
        if cls.cek_bentrok(karyawan, mulai, selesai):
            raise ValueError('Tanggal bentrok dengan pengajuan lain.')
        if jenis == JenisPengajuan.CUTI:
            hari = (selesai - mulai).days + 1
            if hari > karyawan.hitung_sisa_cuti():
                raise ValueError('Sisa kuota cuti tidak mencukupi.')
        return cls.objects.create(karyawan=karyawan, jenis=jenis, tanggal_mulai=mulai,
                                  tanggal_selesai=selesai, alasan=alasan)

    def batalkan(self):
        if self.status != StatusPengajuan.DIAJUKAN:
            raise ValueError('Hanya pengajuan berstatus Diajukan yang dapat dibatalkan.')
        self.status = StatusPengajuan.DIBATALKAN
        self.save(update_fields=['status'])

    def setujui(self, manajer, catatan=''):
        if self.status != StatusPengajuan.DIAJUKAN:
            raise ValueError('Pengajuan ini sudah diputuskan.')
        self.status = StatusPengajuan.DISETUJUI
        self.catatan_verifikasi = catatan
        self.diverifikasi_oleh = manajer
        self.save()
        # Tandai tiap tanggal pada rentang sebagai Izin/Sakit/Cuti di Presensi
        for i in range(self.jumlah_hari):
            Presensi.tandai_status(self.karyawan, self.tanggal_mulai + timedelta(days=i), self.jenis)

    def tolak(self, manajer, catatan):
        if self.status != StatusPengajuan.DIAJUKAN:
            raise ValueError('Pengajuan ini sudah diputuskan.')
        if not catatan:
            raise ValueError('Catatan penolakan wajib diisi.')
        self.status = StatusPengajuan.DITOLAK
        self.catatan_verifikasi = catatan
        self.diverifikasi_oleh = manajer
        self.save()

NOMINAL_POTONGAN_TERLAMBAT = Decimal('10000')  # asumsi simulasi


class Satuan(models.TextChoices):
    KG = 'kg', 'kg'
    POTONG = 'potong', 'potong'


class StatusPayroll(models.TextChoices):
    DRAFT = 'draft', 'Draft'
    MENUNGGU = 'menunggu_verifikasi', 'Menunggu Verifikasi'
    FINAL = 'final', 'Final'


class CapaianKerja(models.Model):
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='capaian')
    tanggal = models.DateField()
    satuan = models.CharField(max_length=10, choices=Satuan.choices)
    volume = models.DecimalField(max_digits=12, decimal_places=2)
    diinput_oleh = models.ForeignKey(Pengguna, null=True, on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['-tanggal', 'karyawan']
        constraints = [
            models.UniqueConstraint(fields=['karyawan', 'tanggal'], name='satu_capaian_per_hari'),
        ]

    def __str__(self):
        return f'{self.karyawan.nama} - {self.tanggal} - {self.volume} {self.satuan}'

    @classmethod
    def catat(cls, karyawan, tanggal, satuan, volume, pengguna):
        """Input ulang pada tanggal yang sama menimpa nilai lama (nilai lama dikembalikan untuk audit)."""
        if volume <= 0:
            raise ValueError('Volume harus lebih besar dari 0.')
        if satuan not in Satuan.values:
            raise ValueError('Satuan tidak valid.')
        if Payroll.periode_terkunci(tanggal):
            raise ValueError('Payroll periode ini sudah Final, capaian terkunci.')
        lama = cls.objects.filter(karyawan=karyawan, tanggal=tanggal).first()
        obj, _ = cls.objects.update_or_create(
            karyawan=karyawan, tanggal=tanggal,
            defaults={'satuan': satuan, 'volume': volume, 'diinput_oleh': pengguna})
        return obj, (str(lama.volume) if lama else '')

    @classmethod
    def total_volume(cls, karyawan, bulan, tahun):
        return cls.objects.filter(
            karyawan=karyawan, tanggal__year=tahun, tanggal__month=bulan,
        ).aggregate(t=models.Sum('volume'))['t'] or Decimal('0')


class Lembur(models.Model):
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='lembur')
    tanggal = models.DateField()
    jam_mulai = models.TimeField()
    jam_selesai = models.TimeField()
    durasi_jam = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    alasan = models.TextField()
    status = models.CharField(max_length=12, choices=StatusPengajuan.choices,
                              default=StatusPengajuan.DIAJUKAN)
    catatan_verifikasi = models.TextField(blank=True)
    diverifikasi_oleh = models.ForeignKey(Pengguna, null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='+')

    class Meta:
        ordering = ['-tanggal', '-id']

    def __str__(self):
        return f'{self.karyawan.nama} - lembur {self.tanggal}'

    def hitung_durasi(self):
        menit = _menit(self.jam_selesai) - _menit(self.jam_mulai)
        self.durasi_jam = (Decimal(menit) / Decimal(60)).quantize(Decimal('0.01'))
        return self.durasi_jam

    @classmethod
    def ajukan(cls, karyawan, tanggal, jam_mulai, jam_selesai, alasan):
        if jam_selesai <= jam_mulai:
            raise ValueError('Jam selesai harus setelah jam mulai.')
        if not alasan:
            raise ValueError('Alasan wajib diisi.')
        if JadwalShift.cari_jadwal(karyawan, tanggal) is None:
            raise ValueError('Tidak ada jadwal pada tanggal tersebut.')
        lembur = cls(karyawan=karyawan, tanggal=tanggal, jam_mulai=jam_mulai,
                     jam_selesai=jam_selesai, alasan=alasan)
        lembur.hitung_durasi()
        lembur.save()
        return lembur

    def setujui(self, manajer, catatan=''):
        if self.status != StatusPengajuan.DIAJUKAN:
            raise ValueError('Pengajuan ini sudah diputuskan.')
        self.status = StatusPengajuan.DISETUJUI
        self.catatan_verifikasi = catatan
        self.diverifikasi_oleh = manajer
        self.save()

    def tolak(self, manajer, catatan):
        if self.status != StatusPengajuan.DIAJUKAN:
            raise ValueError('Pengajuan ini sudah diputuskan.')
        if not catatan:
            raise ValueError('Catatan penolakan wajib diisi.')
        self.status = StatusPengajuan.DITOLAK
        self.catatan_verifikasi = catatan
        self.diverifikasi_oleh = manajer
        self.save()

    @classmethod
    def total_jam_disetujui(cls, karyawan, bulan, tahun):
        return cls.objects.filter(
            karyawan=karyawan, status=StatusPengajuan.DISETUJUI,
            tanggal__year=tahun, tanggal__month=bulan,
        ).aggregate(t=models.Sum('durasi_jam'))['t'] or Decimal('0')


class Payroll(models.Model):
    bulan = models.PositiveSmallIntegerField()
    tahun = models.PositiveSmallIntegerField()
    status = models.CharField(max_length=20, choices=StatusPayroll.choices,
                              default=StatusPayroll.DRAFT)
    total_beban_gaji = models.DecimalField(max_digits=16, decimal_places=2, default=0)
    diverifikasi_oleh = models.ForeignKey(Pengguna, null=True, blank=True,
                                          on_delete=models.SET_NULL, related_name='+')
    tanggal_final = models.DateField(null=True, blank=True)
    catatan_pengembalian = models.TextField(blank=True)
    alasan_buka_kembali = models.TextField(blank=True)

    class Meta:
        ordering = ['-tahun', '-bulan']
        constraints = [
            models.UniqueConstraint(fields=['bulan', 'tahun'], name='satu_payroll_per_periode'),
        ]

    def __str__(self):
        return f'Payroll {self.bulan:02d}/{self.tahun}'

    @classmethod
    def periode_terkunci(cls, tanggal):
        return cls.objects.filter(bulan=tanggal.month, tahun=tanggal.year,
                                  status=StatusPayroll.FINAL).exists()

    @classmethod
    def periksa_kelengkapan(cls, bulan, tahun):
        """Hanya membaca data; hasilnya jumlah temuan (UC-10 langkah 1-3)."""
        hari_ini = timezone.localdate()
        belum_lengkap = Presensi.objects.filter(
            tanggal__year=tahun, tanggal__month=bulan, jam_masuk__isnull=False,
            jam_pulang__isnull=True, tanggal__lt=hari_ini).count()
        izin = PengajuanIzin.objects.filter(
            status=StatusPengajuan.DIAJUKAN, tanggal_mulai__year=tahun,
            tanggal_mulai__month=bulan).count()
        lembur = Lembur.objects.filter(
            status=StatusPengajuan.DIAJUKAN, tanggal__year=tahun, tanggal__month=bulan).count()
        tanpa_capaian = 0
        for p in Presensi.objects.filter(tanggal__year=tahun, tanggal__month=bulan,
                                         jam_pulang__isnull=False, karyawan__tarif_komisi__gt=0):
            if not CapaianKerja.objects.filter(karyawan=p.karyawan, tanggal=p.tanggal).exists():
                tanpa_capaian += 1
        return {'belum_lengkap': belum_lengkap, 'pengajuan': izin + lembur,
                'tanpa_capaian': tanpa_capaian}

    def hitung(self):
        if self.status != StatusPayroll.DRAFT:
            raise ValueError(f'Payroll berstatus {self.get_status_display()}, tidak dapat dihitung ulang.')
        with transaction.atomic():
            self.slip.all().delete()
            for k in Karyawan.objects.filter(status_aktif=True):
                SlipGaji.buat(
                    self, k,
                    Presensi.total_jam_kerja(k, self.bulan, self.tahun),
                    Presensi.jumlah_terlambat_lebih_15(k, self.bulan, self.tahun),
                    Lembur.total_jam_disetujui(k, self.bulan, self.tahun),
                    CapaianKerja.total_volume(k, self.bulan, self.tahun))
            self.hitung_total_beban_gaji()

    def hitung_total_beban_gaji(self):
        total = self.slip.aggregate(t=models.Sum('gaji_bersih'))['t'] or Decimal('0')
        self.total_beban_gaji = total
        self.save(update_fields=['total_beban_gaji'])
        return total

    def ajukan_ke_owner(self):
        if self.status != StatusPayroll.DRAFT or not self.slip.exists():
            raise ValueError('Hanya payroll Draft yang sudah dihitung yang dapat diajukan.')
        self.status = StatusPayroll.MENUNGGU
        self.save(update_fields=['status'])

    def setujui(self, owner):
        if self.status != StatusPayroll.MENUNGGU:
            raise ValueError('Payroll belum berstatus Menunggu Verifikasi.')
        self.status = StatusPayroll.FINAL
        self.tanggal_final = timezone.localdate()
        self.diverifikasi_oleh = owner
        self.save()

    def kembalikan(self, owner, catatan):
        if self.status != StatusPayroll.MENUNGGU:
            raise ValueError('Payroll belum berstatus Menunggu Verifikasi.')
        if not catatan:
            raise ValueError('Catatan pengembalian wajib diisi.')
        self.status = StatusPayroll.DRAFT
        self.catatan_pengembalian = catatan
        self.save(update_fields=['status', 'catatan_pengembalian'])

    def buka_kembali(self, owner, alasan):
        if self.status != StatusPayroll.FINAL:
            raise ValueError('Hanya payroll Final yang dapat dibuka kembali.')
        if not alasan:
            raise ValueError('Alasan pembukaan kembali wajib diisi.')
        self.status = StatusPayroll.DRAFT
        self.alasan_buka_kembali = alasan
        self.save(update_fields=['status', 'alasan_buka_kembali'])


class SlipGaji(models.Model):
    payroll = models.ForeignKey(Payroll, on_delete=models.CASCADE, related_name='slip')
    karyawan = models.ForeignKey(Karyawan, on_delete=models.PROTECT, related_name='slip')
    jam_kerja = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    total_volume = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    tarif_komisi = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    jam_lembur = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    tarif_lembur = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    jumlah_terlambat = models.PositiveSmallIntegerField(default=0)
    gaji_dasar = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    total_komisi = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    upah_lembur = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    potongan_terlambat = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    gaji_bersih = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['payroll', 'karyawan'], name='satu_slip_per_karyawan'),
        ]

    def __str__(self):
        return f'Slip {self.karyawan.nama} {self.payroll}'

    @classmethod
    def buat(cls, payroll, karyawan, jam_kerja, jumlah_terlambat, jam_lembur, total_volume):
        dua = Decimal('0.01')
        slip = cls(payroll=payroll, karyawan=karyawan, jam_kerja=jam_kerja,
                   total_volume=total_volume, tarif_komisi=karyawan.tarif_komisi,
                   jam_lembur=jam_lembur, tarif_lembur=karyawan.tarif_lembur,
                   jumlah_terlambat=jumlah_terlambat)
        if karyawan.status_kerja == StatusKerja.TETAP:
            slip.gaji_dasar = karyawan.gaji_pokok
        else:
            slip.gaji_dasar = (jam_kerja * karyawan.tarif_per_jam).quantize(dua)
        slip.total_komisi = (total_volume * karyawan.tarif_komisi).quantize(dua)
        slip.upah_lembur = (jam_lembur * karyawan.tarif_lembur).quantize(dua)
        slip.potongan_terlambat = jumlah_terlambat * NOMINAL_POTONGAN_TERLAMBAT
        slip.hitung_gaji_bersih()
        slip.save()
        return slip

    def hitung_gaji_bersih(self):
        self.gaji_bersih = (self.gaji_dasar + self.total_komisi
                            + self.upah_lembur - self.potongan_terlambat)
        return self.gaji_bersih

    def buat_pdf(self):
        """Slip gaji sebagai berkas PDF (UC-12). Mengembalikan bytes."""
        from io import BytesIO

        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A5
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.lib.units import cm
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

        def rp(n):
            return 'Rp' + f'{n:,.0f}'.replace(',', '.')

        k, p = self.karyawan, self.payroll
        gaya = getSampleStyleSheet()
        dasar = 'Gaji pokok' if k.status_kerja == StatusKerja.TETAP else f'Gaji dasar ({self.jam_kerja} jam)'
        rincian = [
            ['Komponen', 'Nilai'],
            [dasar, rp(self.gaji_dasar)],
            [f'Komisi ({self.total_volume} x {rp(self.tarif_komisi)})', rp(self.total_komisi)],
            [f'Upah lembur ({self.jam_lembur} jam x {rp(self.tarif_lembur)})', rp(self.upah_lembur)],
            [f'Potongan terlambat ({self.jumlah_terlambat}x)', '-' + rp(self.potongan_terlambat)],
            ['Gaji bersih', rp(self.gaji_bersih)],
        ]
        identitas = Table([['Nama', k.nama], ['NIP', k.nip], ['Jabatan', k.jabatan],
                           ['Status kerja', k.get_status_kerja_display()]],
                          colWidths=[3 * cm, 8 * cm])
        identitas.setStyle(TableStyle([('FONTSIZE', (0, 0), (-1, -1), 9),
                                       ('TOPPADDING', (0, 0), (-1, -1), 2),
                                       ('BOTTOMPADDING', (0, 0), (-1, -1), 2)]))
        tabel = Table(rincian, colWidths=[8 * cm, 3 * cm])
        tabel.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, -1), 9),
            ('ALIGN', (1, 0), (1, -1), 'RIGHT'),
        ]))
        buf = BytesIO()
        doc = SimpleDocTemplate(buf, pagesize=A5, leftMargin=1.9 * cm, rightMargin=1.9 * cm,
                                topMargin=1.5 * cm, bottomMargin=1.5 * cm,
                                title=f'Slip Gaji {k.nama} {p.bulan:02d}-{p.tahun}')
        doc.build([
            Paragraph('Pratama Laundry', gaya['Title']),
            Paragraph(f'Slip Gaji Periode {p.bulan:02d}/{p.tahun}', gaya['Heading3']),
            Spacer(1, 0.3 * cm), identitas, Spacer(1, 0.5 * cm), tabel, Spacer(1, 0.6 * cm),
            Paragraph('Dokumen ini dibuat otomatis oleh sistem.', gaya['Italic']),
        ])
        return buf.getvalue()

# ---- Pengenalan wajah untuk perangkat bersama ----
AMBANG_JARAK = 0.5        # makin kecil makin ketat; sesuaikan setelah uji coba
SELISIH_MINIMAL = 0.05    # kandidat kedua harus lebih jauh dari kandidat pertama
UKURAN_DESKRIPTOR = 128


def validasi_deskriptor(data):
    """Pastikan data berupa 128 angka hingga; mengembalikan list float."""
    if not isinstance(data, list) or len(data) != UKURAN_DESKRIPTOR:
        raise ValueError('Data wajah tidak valid.')
    try:
        nilai = [float(x) for x in data]
    except (TypeError, ValueError):
        raise ValueError('Data wajah tidak valid.')
    if not all(math.isfinite(x) for x in nilai):
        raise ValueError('Data wajah tidak valid.')
    return nilai


class WajahTerdaftar(models.Model):
    """Ciri wajah (128 angka), bukan foto. Satu karyawan punya beberapa sampel."""
    karyawan = models.ForeignKey(Karyawan, on_delete=models.CASCADE, related_name='wajah')
    descriptor = models.JSONField()
    dibuat = models.DateTimeField(auto_now_add=True)
    dibuat_oleh = models.ForeignKey(Pengguna, null=True, on_delete=models.SET_NULL, related_name='+')

    def __str__(self):
        return f'Wajah {self.karyawan.nama} ({self.dibuat:%d/%m/%Y})'

    @classmethod
    def _jarak_terdekat(cls, deskriptor, queryset):
        """Dict karyawan_id -> (jarak terkecil, karyawan)."""
        terbaik = {}
        for w in queryset.select_related('karyawan'):
            try:
                j = math.dist(deskriptor, w.descriptor)
            except (TypeError, ValueError):
                continue
            if w.karyawan_id not in terbaik or j < terbaik[w.karyawan_id][0]:
                terbaik[w.karyawan_id] = (j, w.karyawan)
        return terbaik

    @classmethod
    def kenali(cls, deskriptor):
        terbaik = cls._jarak_terdekat(deskriptor, cls.objects.filter(karyawan__status_aktif=True))
        if not terbaik:
            raise ValueError('Belum ada wajah karyawan yang terdaftar.')
        urut = sorted(terbaik.values(), key=lambda x: x[0])
        jarak, karyawan = urut[0]
        if jarak > AMBANG_JARAK:
            raise ValueError('Wajah tidak dikenali.')
        if len(urut) > 1 and urut[1][0] - jarak < SELISIH_MINIMAL:
            raise ValueError('Wajah ambigu. Coba lagi dari jarak lebih dekat dan tempat lebih terang.')
        return karyawan, jarak

    @classmethod
    def mirip_karyawan_lain(cls, deskriptor, karyawan):
        """Cegah satu orang terdaftar di dua karyawan."""
        terbaik = cls._jarak_terdekat(deskriptor, cls.objects.exclude(karyawan=karyawan))
        for jarak, lain in terbaik.values():
            if jarak <= AMBANG_JARAK:
                return lain
        return None