from datetime import date, time
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (AuditLog, CapaianKerja, JadwalShift, JenisPengajuan, Karyawan, Lembur,
                     Payroll, Peran, PengajuanIzin, Pengguna, Presensi, Satuan)
PESAN_GAGAL = 'Username atau password salah.'


def login_view(request):
    if request.user.is_authenticated:
        return redirect('presensi')
    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        akun = Pengguna.objects.filter(username=username).first()
        if akun is None:
            messages.error(request, PESAN_GAGAL)
        elif not akun.is_active:
            messages.error(request, 'Akun nonaktif, hubungi Manajer.')
        elif akun.sedang_terkunci:
            messages.error(request, 'Akun terkunci sementara. Coba lagi nanti.')
        else:
            user = authenticate(request, username=username, password=password)
            if user is None:
                akun.tambah_percobaan_gagal()
                akun.refresh_from_db()
                if akun.sedang_terkunci:
                    messages.error(request, 'Terlalu banyak percobaan. Akun dikunci 15 menit.')
                else:
                    messages.error(request, PESAN_GAGAL)
            else:
                akun.reset_percobaan_gagal()
                login(request, user)
                return redirect('presensi')
    return render(request, 'kepegawaian/login.html')


@require_POST
def logout_view(request):
    logout(request)
    return redirect('login')


@login_required
def presensi_view(request):
    if request.user.peran == Peran.MANAJER:
        return redirect('dashboard')
    
    if request.user.peran == Peran.OWNER:
        return redirect('dashboard')
    
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return render(request, 'kepegawaian/presensi.html', {'tanpa_karyawan': True})
    hari_ini = timezone.localtime().date()
    konteks = {
        'karyawan': karyawan,
        'hari_ini': hari_ini,
        'jadwal': JadwalShift.cari_jadwal(karyawan, hari_ini),
        'presensi': Presensi.objects.filter(karyawan=karyawan, tanggal=hari_ini).first(),
        'riwayat': Presensi.objects.filter(karyawan=karyawan)[:10],
    }
    return render(request, 'kepegawaian/presensi.html', konteks)


@login_required
@require_POST
def catat_masuk(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    sekarang = timezone.localtime()
    jadwal = JadwalShift.cari_jadwal(karyawan, sekarang.date())
    if jadwal is None:
        messages.error(request, 'Tidak ada jadwal hari ini, hubungi Manajer.')
        return redirect('presensi')
    presensi = (Presensi.objects.filter(karyawan=karyawan, tanggal=sekarang.date()).first()
                or Presensi(karyawan=karyawan, tanggal=sekarang.date(), jadwal=jadwal))
    try:
        presensi.catat_masuk(sekarang.time().replace(second=0, microsecond=0),
                             jadwal.shift.jam_mulai)
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        if presensi.menit_terlambat:
            messages.success(request, f'Presensi masuk tercatat. Terlambat {presensi.menit_terlambat} menit.')
        else:
            messages.success(request, 'Presensi masuk tercatat. Status: Hadir.')
    return redirect('presensi')


@login_required
@require_POST
def catat_pulang(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    sekarang = timezone.localtime()
    presensi = Presensi.objects.filter(karyawan=karyawan, tanggal=sekarang.date()).first()
    if presensi is None:
        messages.error(request, 'Belum ada presensi masuk hari ini.')
        return redirect('presensi')
    try:
        presensi.catat_pulang(sekarang.time().replace(second=0, microsecond=0))
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        jam = presensi.durasi_kerja_menit // 60
        menit = presensi.durasi_kerja_menit % 60
        messages.success(request, f'Presensi pulang tercatat. Durasi kerja {jam} jam {menit} menit.')
    return redirect('presensi')

def _tanggal(teks):
    try:
        return date.fromisoformat(teks)
    except ValueError:
        raise ValueError('Tanggal tidak valid.')


@login_required
def pengajuan_view(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    if request.method == 'POST':
        try:
            mulai = _tanggal(request.POST.get('tanggal_mulai', ''))
            selesai = _tanggal(request.POST.get('tanggal_selesai') or request.POST.get('tanggal_mulai', ''))
            with transaction.atomic():
                p = PengajuanIzin.ajukan(karyawan, request.POST.get('jenis'), mulai, selesai,
                                         request.POST.get('alasan', '').strip())
                AuditLog.catat(request.user, 'AJUKAN', f'Pengajuan #{p.pk} {karyawan.nip}',
                               '', p.get_jenis_display())
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, 'Pengajuan terkirim, menunggu verifikasi Manajer.')
        return redirect('pengajuan')
    return render(request, 'kepegawaian/pengajuan.html', {
        'karyawan': karyawan,
        'daftar': karyawan.pengajuan.all()[:20],
        'sisa_cuti': karyawan.hitung_sisa_cuti(),
        'jenis_pilihan': JenisPengajuan.choices,
    })


@login_required
@require_POST
def batalkan_pengajuan(request, pk):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    p = get_object_or_404(PengajuanIzin, pk=pk, karyawan=karyawan)
    try:
        with transaction.atomic():
            p.batalkan()
            AuditLog.catat(request.user, 'BATALKAN', f'Pengajuan #{p.pk} {karyawan.nip}',
                           'Diajukan', 'Dibatalkan')
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        messages.success(request, 'Pengajuan dibatalkan.')
    return redirect('pengajuan')


@login_required
def verifikasi_view(request):
    if request.user.peran != Peran.MANAJER:
        return redirect('presensi')
    return render(request, 'kepegawaian/verifikasi.html', {
        'daftar': PengajuanIzin.objects.filter(status='diajukan').select_related('karyawan'),
        'daftar_lembur': Lembur.objects.filter(status='diajukan').select_related('karyawan'),
    })


@login_required
@require_POST
def keputusan(request, pk):
    if request.user.peran != Peran.MANAJER:
        return redirect('presensi')
    p = get_object_or_404(PengajuanIzin, pk=pk)
    catatan = request.POST.get('catatan', '').strip()
    setuju = request.POST.get('keputusan') == 'setujui'
    try:
        with transaction.atomic():  # bila log gagal, perubahan dibatalkan (UC-16 A1)
            if setuju:
                p.setujui(request.user, catatan)
            else:
                p.tolak(request.user, catatan)
            AuditLog.catat(request.user, 'SETUJUI' if setuju else 'TOLAK',
                           f'Pengajuan #{p.pk} {p.karyawan.nip}', 'Diajukan', p.get_status_display())
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        messages.success(request, f'Pengajuan {"disetujui" if setuju else "ditolak"}.')
    return redirect('verifikasi')

def peran_wajib(*daftar):
    def dekorator(fn):
        @login_required
        @wraps(fn)
        def pembungkus(request, *args, **kwargs):
            if request.user.peran not in daftar:
                return redirect('presensi')
            return fn(request, *args, **kwargs)
        return pembungkus
    return dekorator


def _angka(teks):
    try:
        return Decimal(teks)
    except (InvalidOperation, TypeError):
        raise ValueError('Angka tidak valid.')


def _jam(teks):
    try:
        return time.fromisoformat(teks)
    except (ValueError, TypeError):
        raise ValueError('Jam tidak valid.')


@peran_wajib(Peran.MANAJER)
def capaian_view(request):
    if request.method == 'POST':
        try:
            karyawan = get_object_or_404(Karyawan, pk=request.POST.get('karyawan'))
            with transaction.atomic():
                c, lama = CapaianKerja.catat(
                    karyawan, _tanggal(request.POST.get('tanggal', '')),
                    request.POST.get('satuan'), _angka(request.POST.get('volume')),
                    request.user)
                AuditLog.catat(request.user, 'CAPAIAN', f'{karyawan.nip} {c.tanggal}',
                               lama, f'{c.volume} {c.satuan}')
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, 'Capaian tersimpan.')
        return redirect('capaian')
    return render(request, 'kepegawaian/capaian.html', {
        'karyawan_list': Karyawan.objects.filter(status_aktif=True, tarif_komisi__gt=0),
        'satuan_pilihan': Satuan.choices,
        'daftar': CapaianKerja.objects.select_related('karyawan')[:15],
    })


@peran_wajib(Peran.KARYAWAN)
def lembur_view(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    if request.method == 'POST':
        try:
            with transaction.atomic():
                l = Lembur.ajukan(karyawan, _tanggal(request.POST.get('tanggal', '')),
                                  _jam(request.POST.get('jam_mulai')),
                                  _jam(request.POST.get('jam_selesai')),
                                  request.POST.get('alasan', '').strip())
                AuditLog.catat(request.user, 'AJUKAN_LEMBUR', f'Lembur #{l.pk} {karyawan.nip}',
                               '', f'{l.durasi_jam} jam')
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, 'Pengajuan lembur terkirim.')
        return redirect('lembur')
    return render(request, 'kepegawaian/lembur.html', {'daftar': karyawan.lembur.all()[:20]})


@peran_wajib(Peran.MANAJER)
@require_POST
def keputusan_lembur(request, pk):
    lembur = get_object_or_404(Lembur, pk=pk)
    catatan = request.POST.get('catatan', '').strip()
    setuju = request.POST.get('keputusan') == 'setujui'
    try:
        with transaction.atomic():
            if setuju:
                lembur.setujui(request.user, catatan)
            else:
                lembur.tolak(request.user, catatan)
            AuditLog.catat(request.user, 'SETUJUI_LEMBUR' if setuju else 'TOLAK_LEMBUR',
                           f'Lembur #{lembur.pk} {lembur.karyawan.nip}', 'Diajukan',
                           lembur.get_status_display())
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        messages.success(request, f'Lembur {"disetujui" if setuju else "ditolak"}.')
    return redirect('verifikasi')


def _periode(request):
    sekarang = timezone.localdate()
    try:
        bulan = int(request.GET.get('bulan', sekarang.month))
        tahun = int(request.GET.get('tahun', sekarang.year))
        if not 1 <= bulan <= 12:
            raise ValueError
    except ValueError:
        bulan, tahun = sekarang.month, sekarang.year
    return bulan, tahun


@peran_wajib(Peran.MANAJER, Peran.OWNER)
def payroll_view(request):
    bulan, tahun = _periode(request)
    payroll = Payroll.objects.filter(bulan=bulan, tahun=tahun).first()
    return render(request, 'kepegawaian/payroll.html', {
        'bulan': bulan, 'tahun': tahun, 'payroll': payroll,
        'slip': payroll.slip.select_related('karyawan').order_by('karyawan__nip') if payroll else [],
        'pemeriksaan': (Payroll.periksa_kelengkapan(bulan, tahun)
                        if request.user.peran == Peran.MANAJER else None),
    })


@peran_wajib(Peran.MANAJER, Peran.OWNER)
@require_POST
def payroll_aksi(request):
    try:
        bulan = int(request.POST['bulan'])
        tahun = int(request.POST['tahun'])
    except (KeyError, ValueError):
        return redirect('payroll')
    aksi = request.POST.get('aksi')
    catatan = request.POST.get('catatan', '').strip()
    peran = request.user.peran
    kembali = redirect(f"{reverse('payroll')}?bulan={bulan}&tahun={tahun}")
    try:
        with transaction.atomic():
            if aksi == 'hitung' and peran == Peran.MANAJER:
                payroll, _ = Payroll.objects.get_or_create(bulan=bulan, tahun=tahun)
                lama = payroll.get_status_display()
                payroll.hitung()
                AuditLog.catat(request.user, 'HITUNG_PAYROLL', str(payroll), lama,
                               f'Draft, total {payroll.total_beban_gaji}')
                pesan = 'Payroll dihitung (status Draft).'
            else:
                payroll = get_object_or_404(Payroll, bulan=bulan, tahun=tahun)
                lama = payroll.get_status_display()
                if aksi == 'ajukan' and peran == Peran.MANAJER:
                    payroll.ajukan_ke_owner()
                    pesan = 'Payroll diajukan ke Owner.'
                elif aksi == 'setujui' and peran == Peran.OWNER:
                    payroll.setujui(request.user)
                    pesan = 'Payroll disetujui (Final).'
                elif aksi == 'kembalikan' and peran == Peran.OWNER:
                    payroll.kembalikan(request.user, catatan)
                    pesan = 'Payroll dikembalikan ke Manajer.'
                elif aksi == 'buka_kembali' and peran == Peran.OWNER:
                    payroll.buka_kembali(request.user, catatan)
                    pesan = 'Payroll dibuka kembali (Draft).'
                else:
                    raise ValueError('Aksi tidak diizinkan.')
                AuditLog.catat(request.user, f'{aksi.upper()}_PAYROLL', str(payroll), lama,
                               payroll.get_status_display())
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        messages.success(request, pesan)
    return kembali


@peran_wajib(Peran.KARYAWAN)
def slip_view(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    daftar = (karyawan.slip.filter(payroll__status='final').select_related('payroll')
              .order_by('-payroll__tahun', '-payroll__bulan'))
    return render(request, 'kepegawaian/slip.html', {'daftar': daftar})

@peran_wajib(Peran.MANAJER, Peran.OWNER)
def audit_view(request):
    """Audit log hanya dibaca; tidak ada operasi ubah atau hapus (UC-15)."""
    qs = AuditLog.objects.select_related('pengguna')
    aksi = request.GET.get('aksi', '').strip()
    dari = request.GET.get('dari', '').strip()
    sampai = request.GET.get('sampai', '').strip()
    if aksi:
        qs = qs.filter(aksi__icontains=aksi)
    try:
        if dari:
            qs = qs.filter(waktu__date__gte=date.fromisoformat(dari))
        if sampai:
            qs = qs.filter(waktu__date__lte=date.fromisoformat(sampai))
    except ValueError:
        messages.error(request, 'Format tanggal filter tidak valid.')
    parameter = request.GET.copy()
    parameter.pop('hal', None)
    return render(request, 'kepegawaian/audit.html', {
        'halaman': Paginator(qs, 25).get_page(request.GET.get('hal')),
        'aksi': aksi, 'dari': dari, 'sampai': sampai,
        'filter_url': parameter.urlencode(),
    })

@peran_wajib(Peran.MANAJER, Peran.OWNER)
def dashboard_view(request):
    hari_ini = timezone.localdate()
    presensi_map = {p.karyawan_id: p for p in Presensi.objects.filter(tanggal=hari_ini)}
    jadwal_map = {j.karyawan_id: j for j in JadwalShift.objects
                  .filter(tanggal=hari_ini, status_jadwal='terbit').select_related('shift')}
    ringkasan = {'hadir': 0, 'terlambat': 0, 'berizin': 0, 'belum': 0}
    baris = []
    for k in Karyawan.objects.filter(status_aktif=True).order_by('nip'):
        p, j = presensi_map.get(k.pk), jadwal_map.get(k.pk)
        if p and p.status_kehadiran in ('hadir', 'terlambat'):
            ringkasan[p.status_kehadiran] += 1
        elif p and p.status_kehadiran in ('izin', 'sakit', 'cuti'):
            ringkasan['berizin'] += 1
        elif j:
            ringkasan['belum'] += 1
        baris.append({'karyawan': k, 'jadwal': j, 'presensi': p})
    return render(request, 'kepegawaian/dashboard.html', {
        'hari_ini': hari_ini,
        'baris': baris,
        'ringkasan': ringkasan,
        'jumlah_karyawan': len(baris),
        'menunggu': (PengajuanIzin.objects.filter(status='diajukan').count()
                     + Lembur.objects.filter(status='diajukan').count()),
        'payroll': Payroll.objects.filter(bulan=hari_ini.month, tahun=hari_ini.year).first(),
    })