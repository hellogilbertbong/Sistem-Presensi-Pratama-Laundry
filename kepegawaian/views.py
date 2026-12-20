from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps
import json
import base64
import binascii
from io import BytesIO

from django.core.files.base import ContentFile

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (AuditLog, CapaianKerja, JadwalShift, JenisPengajuan, Karyawan, Lembur,
                     Payroll, Peran, PengajuanIzin, Pengguna, Presensi, Satuan, Shift,
                     SlipGaji, StatusKerja, WajahTerdaftar, validasi_deskriptor)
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
    Presensi.tandai_kedaluwarsa()
    if request.user.peran == Peran.KIOSK:
        return redirect('kiosk')
    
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


MAKS_FOTO_BYTE = 1_000_000


def _foto_dari_form(request, nip, jenis):
    """Foto selfie dari kamera (data URL JPEG). Melempar ValueError bila tidak valid."""
    data_url = request.POST.get('foto_data', '')
    awalan = 'data:image/jpeg;base64,'
    if not data_url.startswith(awalan):
        raise ValueError('Foto wajib diambil lewat kamera.')
    try:
        mentah = base64.b64decode(data_url[len(awalan):], validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('Foto tidak valid.')
    if not mentah or len(mentah) > MAKS_FOTO_BYTE:
        raise ValueError('Ukuran foto tidak valid (maksimal 1 MB).')
    try:
        from PIL import Image
        gambar = Image.open(BytesIO(mentah))
        if gambar.format != 'JPEG':
            raise ValueError
        gambar.verify()
    except Exception:
        raise ValueError('Berkas foto bukan gambar JPEG yang valid.')
    cap = timezone.localtime().strftime('%Y%m%d%H%M%S')
    return ContentFile(mentah, name=f'{nip}_{cap}_{jenis}.jpg')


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
        presensi.foto_masuk = _foto_dari_form(request, karyawan.nip, 'masuk')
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
        presensi.foto_pulang = _foto_dari_form(request, karyawan.nip, 'pulang')
        presensi.catat_pulang(sekarang.time().replace(second=0, microsecond=0))
    except ValueError as galat:
        messages.error(request, str(galat))
    else:
        jam = presensi.durasi_kerja_menit // 60
        menit = presensi.durasi_kerja_menit % 60
        messages.success(request, f'Presensi pulang tercatat. Durasi kerja {jam} jam {menit} menit.')
    return redirect('presensi')


@login_required
def foto_presensi(request, pk, jenis):
    if request.user.peran == Peran.KIOSK:
        raise Http404
    """Foto hanya untuk pemiliknya, Manajer, dan Owner."""
    if jenis not in ('masuk', 'pulang'):
        raise Http404
    qs = Presensi.objects.select_related('karyawan')
    if request.user.peran == Peran.KARYAWAN:
        qs = qs.filter(karyawan__pengguna=request.user)
    p = get_object_or_404(qs, pk=pk)
    berkas = p.foto_masuk if jenis == 'masuk' else p.foto_pulang
    if not berkas:
        raise Http404
    return FileResponse(berkas.open('rb'), content_type='image/jpeg')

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
    Presensi.tandai_kedaluwarsa()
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

def _senin(teks):
    """Senin pada minggu dari tanggal yang diberikan (default: minggu ini)."""
    try:
        d = date.fromisoformat(teks) if teks else timezone.localdate()
    except ValueError:
        d = timezone.localdate()
    return d - timedelta(days=d.weekday())


@peran_wajib(Peran.MANAJER)
def jadwal_view(request):
    senin = _senin(request.GET.get('minggu') or request.POST.get('minggu'))
    hari = [senin + timedelta(days=i) for i in range(7)]
    karyawan_list = list(Karyawan.objects.filter(status_aktif=True).order_by('nip'))
    shift_list = list(Shift.objects.all())

    if request.method == 'POST':
        aksi = request.POST.get('aksi')
        try:
            with transaction.atomic():
                if aksi in ('simpan', 'terbitkan'):
                    perubahan = 0
                    for k in karyawan_list:
                        for h in hari:
                            nama = f'j_{k.pk}_{h.isoformat()}'
                            if nama not in request.POST:
                                continue  # sel terkunci (sudah Terbit) tidak ikut dikirim
                            nilai = request.POST[nama]
                            if nilai:
                                _, hasil = JadwalShift.susun(k, h, get_object_or_404(Shift, pk=nilai))
                                perubahan += hasil != 'tetap'
                            else:
                                perubahan += JadwalShift.kosongkan(k, h)
                    if perubahan:
                        AuditLog.catat(request.user, 'SUSUN_JADWAL', f'Minggu {senin}', '',
                                       f'{perubahan} perubahan')
                    pesan = f'Jadwal draft tersimpan ({perubahan} perubahan).'
                    if aksi == 'terbitkan':
                        n = JadwalShift.terbitkan_minggu(senin)
                        if n == 0:
                            raise ValueError('Tidak ada jadwal draft untuk diterbitkan pada minggu ini.')
                        AuditLog.catat(request.user, 'TERBITKAN_JADWAL', f'Minggu {senin}',
                                       'Draft', f'Terbit ({n} jadwal)')
                        pesan = f'{n} jadwal diterbitkan. Karyawan sudah bisa presensi sesuai jadwal.'
                elif aksi == 'ubah_terbit':
                    k = get_object_or_404(Karyawan, pk=request.POST.get('karyawan'))
                    tgl = _tanggal(request.POST.get('tanggal', ''))
                    j = get_object_or_404(JadwalShift, karyawan=k, tanggal=tgl)
                    baru = get_object_or_404(Shift, pk=request.POST.get('shift'))
                    alasan = request.POST.get('alasan', '').strip()
                    lama = str(j.shift)
                    j.ubah_terbit(baru, alasan)
                    AuditLog.catat(request.user, 'UBAH_JADWAL_TERBIT', f'{k.nip} {tgl}', lama,
                                   f'{baru} (alasan: {alasan})')
                    pesan = 'Jadwal terbit diubah.'
                else:
                    raise ValueError('Aksi tidak dikenal.')
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, pesan)
        return redirect(f"{reverse('jadwal')}?minggu={senin.isoformat()}")

    peta = {(j.karyawan_id, j.tanggal): j
            for j in JadwalShift.objects.filter(tanggal__range=(hari[0], hari[-1])).select_related('shift')}
    baris = [{'karyawan': k,
              'sel': [{'tanggal': h, 'nama': f'j_{k.pk}_{h.isoformat()}', 'jadwal': peta.get((k.pk, h))}
                      for h in hari]}
             for k in karyawan_list]
    return render(request, 'kepegawaian/jadwal.html', {
        'senin': senin, 'minggu_lalu': senin - timedelta(days=7),
        'minggu_depan': senin + timedelta(days=7), 'hari': hari, 'baris': baris,
        'shift_list': shift_list, 'karyawan_list': karyawan_list,
        'jumlah_draft': sum(1 for j in peta.values() if j.status_jadwal == 'draft'),
    })


@peran_wajib(Peran.KARYAWAN)
def jadwal_saya_view(request):
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    hari_ini = timezone.localdate()
    daftar = JadwalShift.objects.filter(
        karyawan=karyawan, status_jadwal='terbit',
        tanggal__gte=hari_ini, tanggal__lte=hari_ini + timedelta(days=13),
    ).select_related('shift')
    return render(request, 'kepegawaian/jadwal_saya.html', {'daftar': daftar, 'hari_ini': hari_ini})

def _ringkas(p):
    masuk = p.jam_masuk.strftime('%H:%M') if p.jam_masuk else '-'
    pulang = p.jam_pulang.strftime('%H:%M') if p.jam_pulang else '-'
    return f'masuk {masuk}, pulang {pulang}, {p.get_status_kehadiran_display() or "-"}'


@peran_wajib(Peran.MANAJER)
def koreksi_view(request):
    Presensi.tandai_kedaluwarsa()
    if request.method == 'POST':
        try:
            bulan, tahun = int(request.POST['bulan']), int(request.POST['tahun'])
        except (KeyError, ValueError):
            bulan, tahun = _periode(request)
        try:
            with transaction.atomic():
                masuk = _jam(request.POST.get('jam_masuk'))
                pulang = _jam(request.POST['jam_pulang']) if request.POST.get('jam_pulang') else None
                alasan = request.POST.get('alasan', '').strip()
                if request.POST.get('aksi') == 'manual':
                    k = get_object_or_404(Karyawan, pk=request.POST.get('karyawan'))
                    p = Presensi.catat_manual(k, _tanggal(request.POST.get('tanggal', '')),
                                              masuk, pulang, alasan)
                    lama, aksi = '', 'TAMBAH_PRESENSI'
                else:
                    p = get_object_or_404(Presensi, pk=request.POST.get('pk'))
                    lama, aksi = _ringkas(p), 'KOREKSI_PRESENSI'
                    p.koreksi(masuk, pulang, alasan)
                AuditLog.catat(request.user, aksi, f'{p.karyawan.nip} {p.tanggal}', lama,
                               f'{_ringkas(p)} (alasan: {alasan})')
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, 'Presensi disimpan.')
        return redirect(f"{reverse('koreksi')}?bulan={bulan}&tahun={tahun}")

    bulan, tahun = _periode(request)
    semua = request.GET.get('semua') == '1'
    daftar = Presensi.objects.filter(tanggal__year=tahun, tanggal__month=bulan).select_related('karyawan')
    if not semua:
        daftar = daftar.filter(status_kehadiran='belum_lengkap')
    return render(request, 'kepegawaian/koreksi.html', {
        'bulan': bulan, 'tahun': tahun, 'semua': semua,
        'daftar': daftar.order_by('-tanggal', 'karyawan__nip'),
        'terkunci': Payroll.objects.filter(bulan=bulan, tahun=tahun, status='final').exists(),
        'karyawan_list': Karyawan.objects.filter(status_aktif=True).order_by('nip'),
    })

def _data_karyawan(post):
    nama = post.get('nama', '').strip()
    jabatan = post.get('jabatan', '').strip()
    if not nama or not jabatan:
        raise ValueError('Nama dan jabatan wajib diisi.')
    status = post.get('status_kerja')
    if status not in StatusKerja.values:
        raise ValueError('Status kerja tidak valid.')
    angka = {k: _angka(post.get(k) or '0')
             for k in ('gaji_pokok', 'tarif_per_jam', 'tarif_komisi', 'tarif_lembur')}
    if any((not v.is_finite()) or v < 0 for v in angka.values()):
        raise ValueError('Nominal tidak valid atau negatif.')
    if status == 'tetap' and angka['gaji_pokok'] <= 0:
        raise ValueError('Karyawan tetap wajib punya gaji pokok.')
    if status == 'harian' and angka['tarif_per_jam'] <= 0:
        raise ValueError('Karyawan harian wajib punya tarif per jam.')
    try:
        kuota = int(post.get('kuota_cuti_tahunan') or 0)
    except ValueError:
        raise ValueError('Kuota cuti tidak valid.')
    if kuota < 0:
        raise ValueError('Kuota cuti tidak boleh negatif.')
    return {'nama': nama, 'alamat': post.get('alamat', '').strip(),
            'no_kontak': post.get('no_kontak', '').strip(), 'jabatan': jabatan,
            'status_kerja': status, **angka, 'kuota_cuti_tahunan': kuota,
            'tanggal_masuk': _tanggal(post.get('tanggal_masuk', ''))}


def _ringkas_karyawan(k):
    return (f'{k.nama}, {k.jabatan}, {k.status_kerja}, pokok {k.gaji_pokok}, '
            f'per jam {k.tarif_per_jam}, komisi {k.tarif_komisi}, lembur {k.tarif_lembur}, '
            f'kuota cuti {k.kuota_cuti_tahunan}')


@peran_wajib(Peran.MANAJER)
def karyawan_view(request):
    if request.method == 'POST':
        try:
            with transaction.atomic():
                data = _data_karyawan(request.POST)
                data['nip'] = request.POST.get('nip', '').strip()
                if not data['nip']:
                    raise ValueError('NIP wajib diisi.')
                k = Karyawan.daftarkan(request.POST.get('username', '').strip(),
                                       request.POST.get('password', ''), data)
                AuditLog.catat(request.user, 'TAMBAH_KARYAWAN', k.nip, '', _ringkas_karyawan(k))
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, f'Karyawan {k.nama} ditambahkan.')
        return redirect('karyawan')
    return render(request, 'kepegawaian/karyawan.html', {
        'daftar': Karyawan.objects.select_related('pengguna').order_by('-status_aktif', 'nip'),
        'status_pilihan': StatusKerja.choices,
    })


@peran_wajib(Peran.MANAJER)
def karyawan_ubah(request, pk):
    k = get_object_or_404(Karyawan.objects.select_related('pengguna'), pk=pk)
    if request.method == 'POST':
        try:
            with transaction.atomic():
                lama = _ringkas_karyawan(k)
                k.ubah_data(_data_karyawan(request.POST))
                AuditLog.catat(request.user, 'UBAH_KARYAWAN', k.nip, lama, _ringkas_karyawan(k))
        except ValueError as galat:
            messages.error(request, str(galat))
            return redirect('karyawan_ubah', pk=pk)
        messages.success(request, 'Data karyawan diperbarui.')
        return redirect('karyawan')
    return render(request, 'kepegawaian/karyawan_ubah.html',
                  {'k': k, 'status_pilihan': StatusKerja.choices})


@peran_wajib(Peran.MANAJER)
@require_POST
def karyawan_nonaktif(request, pk):
    k = get_object_or_404(Karyawan, pk=pk)
    if not k.status_aktif:
        messages.error(request, 'Karyawan sudah nonaktif.')
    else:
        with transaction.atomic():
            k.nonaktifkan()
            AuditLog.catat(request.user, 'NONAKTIFKAN_KARYAWAN', k.nip, 'Aktif', 'Nonaktif')
        messages.success(request, f'{k.nama} dinonaktifkan. Riwayat presensi tetap tersimpan.')
    return redirect('karyawan')


@peran_wajib(Peran.MANAJER)
@require_POST
def karyawan_reset_sandi(request, pk):
    k = get_object_or_404(Karyawan.objects.select_related('pengguna'), pk=pk)
    baru = request.POST.get('password', '')
    try:
        validate_password(baru, k.pengguna)
    except ValidationError as galat:
        messages.error(request, ' '.join(galat.messages))
    else:
        akun = k.pengguna
        akun.set_password(baru)
        akun.percobaan_gagal = 0
        akun.terkunci_sampai = None
        akun.save()
        AuditLog.catat(request.user, 'RESET_SANDI', k.nip, '', 'Password diganti')
        messages.success(request, 'Password diganti dan akun dibuka dari kuncinya.')
    return redirect('karyawan_ubah', pk=pk)

@login_required
def slip_unduh(request, pk):
    if request.user.peran == Peran.KIOSK:
        raise Http404
    """Unduh slip PDF. Karyawan hanya slip miliknya; slip hanya untuk payroll Final."""
    qs = SlipGaji.objects.select_related('payroll', 'karyawan').filter(payroll__status='final')
    if request.user.peran == Peran.KARYAWAN:
        qs = qs.filter(karyawan__pengguna=request.user)
    slip = get_object_or_404(qs, pk=pk)
    try:
        isi = slip.buat_pdf()
    except ImportError:
        messages.error(request, 'Pustaka PDF belum terpasang. Jalankan: pip install reportlab')
        return redirect('presensi')
    respons = HttpResponse(isi, content_type='application/pdf')
    respons['Content-Disposition'] = (
        f'attachment; filename="slip-gaji-{slip.payroll.tahun}-{slip.payroll.bulan:02d}-{slip.karyawan.nip}.pdf"')
    return respons

@peran_wajib(Peran.KARYAWAN)
def presensi_kamera_view(request, jenis):
    """Halaman absen masuk atau pulang dengan deteksi wajah otomatis."""
    if jenis not in ('masuk', 'pulang'):
        raise Http404
    karyawan = getattr(request.user, 'karyawan', None)
    if karyawan is None:
        return redirect('presensi')
    hari_ini = timezone.localtime().date()
    jadwal = JadwalShift.cari_jadwal(karyawan, hari_ini)
    presensi = Presensi.objects.filter(karyawan=karyawan, tanggal=hari_ini).first()
    alasan = ''
    if jenis == 'masuk':
        if jadwal is None:
            alasan = 'Tidak ada jadwal terbit hari ini, hubungi Manajer.'
        elif presensi and presensi.jam_masuk:
            alasan = 'Presensi masuk hari ini sudah tercatat.'
    else:
        if presensi is None or not presensi.jam_masuk:
            alasan = 'Belum ada presensi masuk hari ini.'
        elif presensi.jam_pulang:
            alasan = 'Presensi pulang hari ini sudah tercatat.'
    return render(request, 'kepegawaian/presensi_kamera.html', {
        'jenis': jenis, 'karyawan': karyawan, 'jadwal': jadwal,
        'boleh': not alasan, 'alasan': alasan,
    })

def _catat_presensi(request, karyawan, jenis):
    """Catat presensi masuk atau pulang untuk karyawan hasil pengenalan wajah."""
    sekarang = timezone.localtime()
    foto = _foto_dari_form(request, karyawan.nip, jenis)
    presensi = Presensi.objects.filter(karyawan=karyawan, tanggal=sekarang.date()).first()
    jam = sekarang.time().replace(second=0, microsecond=0)
    if jenis == 'masuk':
        jadwal = JadwalShift.cari_jadwal(karyawan, sekarang.date())
        if jadwal is None:
            raise ValueError('tidak ada jadwal terbit hari ini.')
        presensi = presensi or Presensi(karyawan=karyawan, tanggal=sekarang.date(), jadwal=jadwal)
        presensi.foto_masuk = foto
        presensi.catat_masuk(jam, jadwal.shift.jam_mulai)
    else:
        if presensi is None:
            raise ValueError('belum ada presensi masuk hari ini.')
        presensi.foto_pulang = foto
        presensi.catat_pulang(jam)
    return presensi


@peran_wajib(Peran.KIOSK)
def kiosk_view(request):
    return render(request, 'kepegawaian/kiosk.html')


@peran_wajib(Peran.KIOSK)
def kiosk_kamera_view(request, jenis):
    if jenis not in ('masuk', 'pulang'):
        raise Http404
    terdaftar = (WajahTerdaftar.objects.filter(karyawan__status_aktif=True)
                 .values('karyawan').distinct().count())
    return render(request, 'kepegawaian/kiosk_kamera.html',
                  {'jenis': jenis, 'jumlah_terdaftar': terdaftar})


@peran_wajib(Peran.KIOSK)
@require_POST
def kiosk_proses(request, jenis):
    if jenis not in ('masuk', 'pulang'):
        raise Http404
    karyawan = None
    try:
        try:
            deskriptor = validasi_deskriptor(json.loads(request.POST.get('descriptor', '')))
        except json.JSONDecodeError:
            raise ValueError('Data wajah tidak valid.')
        karyawan, jarak = WajahTerdaftar.kenali(deskriptor)
        with transaction.atomic():
            p = _catat_presensi(request, karyawan, jenis)
            AuditLog.catat(request.user, f'PRESENSI_KIOSK_{jenis.upper()}', karyawan.nip, '',
                           f'{p.get_status_kehadiran_display()} (jarak wajah {jarak:.3f})')
    except ValueError as galat:
        awalan = f'{karyawan.nama}: ' if karyawan else ''
        return JsonResponse({'ok': False, 'pesan': awalan + str(galat)})
    if jenis == 'masuk':
        pesan = f'Masuk {p.jam_masuk:%H:%M}. ' + (
            f'Terlambat {p.menit_terlambat} menit.' if p.menit_terlambat else 'Hadir tepat waktu.')
    else:
        pesan = (f'Pulang {p.jam_pulang:%H:%M}. '
                 f'Durasi kerja {p.durasi_kerja_menit // 60} jam {p.durasi_kerja_menit % 60} menit.')
    return JsonResponse({'ok': True, 'nama': karyawan.nama, 'pesan': pesan})


@peran_wajib(Peran.MANAJER)
def wajah_view(request, pk):
    k = get_object_or_404(Karyawan, pk=pk)
    if request.method == 'POST':
        try:
            with transaction.atomic():
                if request.POST.get('aksi') == 'hapus':
                    n = k.wajah.count()
                    k.wajah.all().delete()
                    AuditLog.catat(request.user, 'HAPUS_WAJAH', k.nip, f'{n} sampel', '')
                    pesan = 'Data wajah dihapus.'
                else:
                    if request.POST.get('persetujuan') != '1':
                        raise ValueError('Persetujuan karyawan wajib dicentang.')
                    try:
                        daftar = json.loads(request.POST.get('descriptors', '[]'))
                    except json.JSONDecodeError:
                        raise ValueError('Data sampel tidak valid.')
                    if not isinstance(daftar, list) or not 3 <= len(daftar) <= 10:
                        raise ValueError('Ambil 3 sampai 10 sampel wajah.')
                    nilai = [validasi_deskriptor(d) for d in daftar]
                    for d in nilai:
                        lain = WajahTerdaftar.mirip_karyawan_lain(d, k)
                        if lain:
                            raise ValueError(f'Wajah ini sangat mirip dengan {lain.nama}. '
                                             'Satu orang tidak boleh terdaftar dua kali.')
                    k.wajah.all().delete()
                    WajahTerdaftar.objects.bulk_create(
                        [WajahTerdaftar(karyawan=k, descriptor=d, dibuat_oleh=request.user) for d in nilai])
                    AuditLog.catat(request.user, 'DAFTAR_WAJAH', k.nip, '', f'{len(nilai)} sampel')
                    pesan = f'{len(nilai)} sampel wajah tersimpan.'
        except ValueError as galat:
            messages.error(request, str(galat))
        else:
            messages.success(request, pesan)
        return redirect('wajah', pk=pk)
    return render(request, 'kepegawaian/wajah.html', {'k': k, 'jumlah': k.wajah.count()})