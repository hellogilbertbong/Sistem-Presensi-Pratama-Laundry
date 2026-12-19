from django.urls import path

from . import views

urlpatterns = [
    path('', views.presensi_view, name='presensi'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('presensi/masuk/', views.catat_masuk, name='catat_masuk'),
    path('presensi/pulang/', views.catat_pulang, name='catat_pulang'),
    path('pengajuan/', views.pengajuan_view, name='pengajuan'),
    path('pengajuan/<int:pk>/batalkan/', views.batalkan_pengajuan, name='batalkan_pengajuan'),
    path('verifikasi/', views.verifikasi_view, name='verifikasi'),
    path('verifikasi/<int:pk>/', views.keputusan, name='keputusan'),
    path('capaian/', views.capaian_view, name='capaian'),
    path('lembur/', views.lembur_view, name='lembur'),
    path('verifikasi/lembur/<int:pk>/', views.keputusan_lembur, name='keputusan_lembur'),
    path('payroll/', views.payroll_view, name='payroll'),
    path('payroll/aksi/', views.payroll_aksi, name='payroll_aksi'),
    path('slip/', views.slip_view, name='slip'),
    path('audit/', views.audit_view, name='audit'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('jadwal/', views.jadwal_view, name='jadwal'),
    path('jadwal-saya/', views.jadwal_saya_view, name='jadwal_saya'),
    path('koreksi/', views.koreksi_view, name='koreksi'),
    path('karyawan/', views.karyawan_view, name='karyawan'),
    path('karyawan/<int:pk>/', views.karyawan_ubah, name='karyawan_ubah'),
    path('karyawan/<int:pk>/nonaktifkan/', views.karyawan_nonaktif, name='karyawan_nonaktif'),
    path('karyawan/<int:pk>/reset-sandi/', views.karyawan_reset_sandi, name='karyawan_reset_sandi'),
    path('slip/<int:pk>/pdf/', views.slip_unduh, name='slip_unduh'),
]