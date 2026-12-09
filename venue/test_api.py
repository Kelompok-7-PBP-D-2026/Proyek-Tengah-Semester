from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from donasi.models import Donasi
from profil.models import ProfilDonor, ProfilPenerima

from .models import Venue

User = get_user_model()

DATA = {
    "nama": "Lobi Gedung A",
    "fakultas": "fasilkom",
    "latitude": "-6.364100",
    "longitude": "106.827200",
    "alamat": "Gedung A, lantai 1",
    "deskripsi_akses": "Dekat lift.",
}


def buat_donasi(donor, lokasi, porsi=10, selesai_dalam=timedelta(hours=3)):
    sekarang = timezone.now()
    return Donasi.objects.create(
        donor=donor,
        nama="Nasi",
        jumlah_porsi=porsi,
        lokasi=lokasi,
        waktu_tersedia=sekarang - timedelta(hours=1),
        waktu_akhir_pengambilan=sekarang + selesai_dalam,
    )


class VenueApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = User.objects.create_user("admin", password="x", is_staff=True)
        cls.donor = User.objects.create_user("donor", password="x")
        ProfilDonor.objects.create(user=cls.donor, nama_unit="BEM", kontak="a@b.c")
        cls.penerima = User.objects.create_user("penerima", password="x")
        ProfilPenerima.objects.create(
            user=cls.penerima, nama_lengkap="Budi", nim="2506000001", fakultas="fasilkom", kontak="a@b.c"
        )
        cls.venue = Venue.objects.create(
            nama="Aula FEB", fakultas="feb", latitude="-6.3588", longitude="106.8264"
        )
        cls.list_url = reverse("venue:api-venue-list")
        cls.detail_url = reverse("venue:api-venue-detail", args=[cls.venue.pk])

    # --- baca ---

    def test_baca_terbuka_untuk_umum(self):
        r = self.client.get(self.list_url)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()[0]["fakultas_display"], "Fakultas Ekonomi")
        self.assertEqual(self.client.get(self.detail_url).status_code, 200)

    # --- tulis: izin ---

    def test_anonim_tidak_boleh_menulis(self):
        self.assertEqual(self.client.post(self.list_url, DATA, content_type="application/json").status_code, 403)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 403)

    def test_penerima_tidak_boleh_menulis(self):
        self.client.force_login(self.penerima)
        self.assertEqual(self.client.post(self.list_url, DATA, content_type="application/json").status_code, 403)
        self.assertEqual(self.client.patch(self.detail_url, {"nama": "X"}, content_type="application/json").status_code, 403)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 403)
        self.assertTrue(Venue.objects.filter(pk=self.venue.pk).exists())

    def test_donor_dan_admin_boleh_membuat_dan_pembuat_dicatat_server(self):
        for user in (self.donor, self.admin):
            self.client.force_login(user)
            data = {**DATA, "nama": f"Venue {user.username}", "dibuat_oleh": self.penerima.pk}
            r = self.client.post(self.list_url, data, content_type="application/json")
            self.assertEqual(r.status_code, 201, r.content)
            self.assertEqual(r.json()["dibuat_oleh"], user.pk, "dibuat_oleh dari request harus diabaikan")

    def test_admin_boleh_mengubah(self):
        self.client.force_login(self.admin)
        r = self.client.patch(self.detail_url, {"nama": "Aula FEB Baru"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.venue.refresh_from_db()
        self.assertEqual(self.venue.nama, "Aula FEB Baru")

    # --- validasi ---

    def test_nama_ganda_dibalas_400_bukan_500(self):
        self.client.force_login(self.donor)
        data = {**DATA, "nama": "aula feb", "fakultas": "feb"}
        r = self.client.post(self.list_url, data, content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertIn("nama", r.json())

    def test_ubah_tanpa_mengganti_nama_tidak_dianggap_ganda(self):
        self.client.force_login(self.donor)
        r = self.client.patch(self.detail_url, {"deskripsi_akses": "Baru"}, content_type="application/json")
        self.assertEqual(r.status_code, 200)

    def test_koordinat_di_luar_rentang_ditolak(self):
        self.client.force_login(self.donor)
        r = self.client.post(self.list_url, {**DATA, "latitude": "91.000000"}, content_type="application/json")
        self.assertEqual(r.status_code, 400)

    # --- hapus ---

    def test_hapus_tanpa_donasi_aktif(self):
        self.client.force_login(self.donor)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 204)
        self.assertFalse(Venue.objects.filter(pk=self.venue.pk).exists())

    def test_hapus_ditolak_409_bila_ada_donasi_aktif(self):
        buat_donasi(self.donor, "Aula FEB")
        buat_donasi(self.donor, "aula feb", porsi=5)
        self.client.force_login(self.admin)
        r = self.client.delete(self.detail_url)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"], "Ada 2 donasi aktif di venue ini. Pindahkan lokasinya dulu.")
        self.assertTrue(Venue.objects.filter(pk=self.venue.pk).exists())

    def test_donasi_habis_atau_lewat_waktu_tidak_menghalangi_hapus(self):
        buat_donasi(self.donor, "Aula FEB", porsi=0)
        buat_donasi(self.donor, "Aula FEB", selesai_dalam=timedelta(minutes=-5))
        self.client.force_login(self.admin)
        self.assertEqual(self.client.delete(self.detail_url).status_code, 204)
