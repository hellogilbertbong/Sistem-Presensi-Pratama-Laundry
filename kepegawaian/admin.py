from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import (AuditLog, CapaianKerja, JadwalShift, Karyawan, Lembur, Payroll,
                     PengajuanIzin, Pengguna, Presensi, Shift, SlipGaji)


@admin.register(Pengguna)
class PenggunaAdmin(UserAdmin):
    fieldsets = UserAdmin.fieldsets + (
        ('Peran dan keamanan', {'fields': ('peran', 'percobaan_gagal', 'terkunci_sampai')}),
    )
    list_display = ('username', 'peran', 'is_active')


@admin.register(Karyawan)
class KaryawanAdmin(admin.ModelAdmin):
    list_display = ('nip', 'nama', 'jabatan', 'status_kerja', 'status_aktif')
    search_fields = ('nip', 'nama')


@admin.register(Shift)
class ShiftAdmin(admin.ModelAdmin):
    list_display = ('nama_shift', 'jam_mulai', 'jam_selesai')


@admin.register(JadwalShift)
class JadwalShiftAdmin(admin.ModelAdmin):
    list_display = ('karyawan', 'tanggal', 'shift', 'status_jadwal')
    list_filter = ('status_jadwal', 'tanggal')


@admin.register(Presensi)
class PresensiAdmin(admin.ModelAdmin):
    list_display = ('karyawan', 'tanggal', 'jam_masuk', 'jam_pulang', 'status_kehadiran',
                    'menit_terlambat', 'durasi_kerja_menit')
    list_filter = ('status_kehadiran', 'tanggal')


@admin.register(PengajuanIzin)
class PengajuanIzinAdmin(admin.ModelAdmin):
    list_display = ('karyawan', 'jenis', 'tanggal_mulai', 'tanggal_selesai', 'status')
    list_filter = ('status', 'jenis')


@admin.register(CapaianKerja)
class CapaianKerjaAdmin(admin.ModelAdmin):
    list_display = ('karyawan', 'tanggal', 'volume', 'satuan')


@admin.register(Lembur)
class LemburAdmin(admin.ModelAdmin):
    list_display = ('karyawan', 'tanggal', 'durasi_jam', 'status')
    list_filter = ('status',)


@admin.register(Payroll)
class PayrollAdmin(admin.ModelAdmin):
    list_display = ('bulan', 'tahun', 'status', 'total_beban_gaji')


@admin.register(SlipGaji)
class SlipGajiAdmin(admin.ModelAdmin):
    list_display = ('payroll', 'karyawan', 'gaji_dasar', 'total_komisi', 'upah_lembur',
                    'potongan_terlambat', 'gaji_bersih')


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ('waktu', 'pengguna', 'aksi', 'objek')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False