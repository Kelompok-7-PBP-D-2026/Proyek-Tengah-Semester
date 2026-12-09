from datetime import date, datetime, timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from klaim.models import Claim, ClaimStatus

from .klaim_adapter import REPORT_TIME_ZONE
from .models import Laporan
from .services import RingkasanDampak

BASE = "/laporan/api/laporan/"
PROVIDER = "laporan.test_api.provider_a"
PROVIDER_B = "laporan.test_api.provider_b"
PROVIDER_GAGAL = "laporan.test_api.provider_gagal"


def provider_a(start, end):
    return RingkasanDampak(
        total_porsi=25,
        jumlah_donor=1,
        jumlah_penerima=7,
        jumlah_klaim=9,
        rincian_donor=[
            {
                "donor_id": 1,
                "nama": "Kantin A",
                "jenis": "Kantin Kampus",
                "total_porsi": 25,
                "jumlah_penerima": 7,
            }
        ],
    )


def provider_b(start, end):
    return RingkasanDampak(total_porsi=99, jumlah_donor=3, jumlah_penerima=8)


def provider_gagal(start, end):
    raise ValueError("sumber data rusak")


@override_settings(ROOT_URLCONF="pts_project.urls", LAPORAN_AGGREGATOR=PROVIDER)
class LaporanApiTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user(username="admin-api", is_staff=True)
        cls.superuser = User.objects.create_user(
            username="super-api", is_superuser=True
        )
        cls.biasa = User.objects.create_user(username="biasa-api")
        cls.laporan = Laporan.objects.create(
            judul="Laporan Oktober",
            periode_mulai=date(2026, 10, 1),
            periode_selesai=date(2026, 10, 31),
            dibuat_oleh=cls.admin,
        )

    def setUp(self):
        self.client = APIClient()
        self.client.force_login(self.admin)

    def detail(self, pk=None):
        return f"{BASE}{pk or self.laporan.pk}/"

    def payload(self, **overrides):
        return {
            "judul": "Laporan Baru",
            "periode_mulai": "2026-11-01",
            "periode_selesai": "2026-11-30",
            "catatan": "Catatan",
            **overrides,
        }

    # --- hak akses ---------------------------------------------------------

    def test_anonim_ditolak_di_semua_endpoint(self):
        self.client.logout()
        for method, url in [
            ("get", BASE),
            ("post", BASE),
            ("get", self.detail()),
            ("put", self.detail()),
            ("patch", self.detail()),
            ("delete", self.detail()),
            ("post", f"{self.detail()}hitung-ulang/"),
            ("get", f"{BASE}pratinjau/"),
            ("get", f"{BASE}ringkasan/"),
            ("get", f"{BASE}akses/"),
        ]:
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)

    def test_pengguna_biasa_ditolak_di_semua_endpoint_laporan(self):
        self.client.force_login(self.biasa)
        for method, url in [
            ("get", BASE),
            ("post", BASE),
            ("get", self.detail()),
            ("put", self.detail()),
            ("patch", self.detail()),
            ("delete", self.detail()),
            ("post", f"{self.detail()}hitung-ulang/"),
            ("get", f"{BASE}pratinjau/"),
        ]:
            with self.subTest(method=method, url=url):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
        self.assertTrue(Laporan.objects.filter(pk=self.laporan.pk).exists())

    def test_akses_memberi_tahu_peran_pengguna_login(self):
        self.assertEqual(self.client.get(f"{BASE}akses/").json(), {"admin": True})
        self.client.force_login(self.superuser)
        self.assertEqual(self.client.get(f"{BASE}akses/").json(), {"admin": True})
        self.client.force_login(self.biasa)
        self.assertEqual(self.client.get(f"{BASE}akses/").json(), {"admin": False})

    def test_ringkasan_dapat_diakses_pengguna_biasa_dan_admin(self):
        for akun in (self.biasa, self.admin):
            with self.subTest(user=akun.username):
                self.client.force_login(akun)
                response = self.client.get(f"{BASE}ringkasan/")
                self.assertEqual(response.status_code, 200)
                data = response.json()
                self.assertEqual(data["total_porsi"], 25)
                self.assertEqual(data["jumlah_donor"], 1)
                self.assertEqual(data["jumlah_penerima"], 7)
                self.assertEqual(data["jumlah_klaim"], 9)
                self.assertIn("periode_mulai", data)
                self.assertIn("periode_selesai", data)
                self.assertNotIn("rincian_donor", data)

    def test_ringkasan_gagal_503(self):
        self.client.force_login(self.biasa)
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_GAGAL), self.assertLogs(
            "laporan.api", "WARNING"
        ):
            response = self.client.get(f"{BASE}ringkasan/")
        self.assertEqual(response.status_code, 503)

    def test_admin_nonaktif_ditolak(self):
        self.admin.is_active = False
        self.admin.save()
        self.assertEqual(self.client.get(BASE).status_code, 403)

    def test_mutasi_dengan_sesi_wajib_csrf(self):
        client = APIClient(enforce_csrf_checks=True)
        client.force_login(self.admin)
        self.assertEqual(client.post(BASE, self.payload(), format="json").status_code, 403)
        self.assertEqual(client.delete(self.detail()).status_code, 403)
        self.assertTrue(Laporan.objects.filter(pk=self.laporan.pk).exists())

    # --- baca --------------------------------------------------------------

    def test_daftar_berhalaman_dan_ringan(self):
        response = self.client.get(BASE)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["count"], 1)
        item = data["results"][0]
        self.assertEqual(item["judul"], "Laporan Oktober")
        self.assertEqual(item["status"], "draf")
        self.assertEqual(item["dibuat_oleh"], "admin-api")
        self.assertNotIn("rincian_donor", item)

    def test_daftar_bisa_dicari_dan_difilter(self):
        Laporan.objects.create(
            judul="Laporan Desember",
            periode_mulai=date(2026, 12, 1),
            periode_selesai=date(2026, 12, 7),
            dibuat_oleh=self.admin,
            status=Laporan.Status.SIAP,
            total_porsi=1,
            jumlah_donor=1,
            jumlah_penerima=1,
            dihitung_pada="2026-12-07T10:00:00Z",
        )
        self.assertEqual(self.client.get(f"{BASE}?q=desember").json()["count"], 1)
        self.assertEqual(self.client.get(f"{BASE}?status=siap").json()["count"], 1)
        self.assertEqual(self.client.get(f"{BASE}?status=draf").json()["count"], 1)
        self.assertEqual(self.client.get(f"{BASE}?status=ngawur").status_code, 400)

    def test_detail_memuat_rincian_donor(self):
        self.client.post(BASE, self.payload(), format="json")
        baru = Laporan.objects.get(judul="Laporan Baru")
        data = self.client.get(self.detail(baru.pk)).json()
        self.assertEqual(data["rincian_donor"][0]["nama"], "Kantin A")
        self.assertEqual(data["total_porsi"], 25)

    def test_detail_tidak_ditemukan(self):
        self.assertEqual(self.client.get(self.detail(9999)).status_code, 404)

    # --- buat --------------------------------------------------------------

    def test_buat_langsung_menghitung_dan_memakai_admin_login(self):
        response = self.client.post(BASE, self.payload(), format="json")
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["status"], "siap")
        self.assertEqual(data["total_porsi"], 25)
        self.assertEqual(data["jumlah_klaim"], 9)
        laporan = Laporan.objects.get(pk=data["id"])
        self.assertEqual(laporan.dibuat_oleh, self.admin)

    def test_buat_mengabaikan_field_yang_tidak_boleh_dikirim(self):
        response = self.client.post(
            BASE,
            self.payload(
                total_porsi=1_000_000, status="siap", dibuat_oleh=self.biasa.pk
            ),
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        laporan = Laporan.objects.get(pk=response.json()["id"])
        self.assertEqual(laporan.total_porsi, 25)
        self.assertEqual(laporan.dibuat_oleh, self.admin)

    def test_buat_tanpa_judul_memakai_judul_otomatis(self):
        response = self.client.post(BASE, self.payload(judul=""), format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["judul"], "Laporan Dampak November 2026")

    def test_buat_periode_terbalik_ditolak(self):
        response = self.client.post(
            BASE,
            self.payload(periode_mulai="2026-11-30", periode_selesai="2026-11-01"),
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("periode_selesai", response.json()["errors"])
        self.assertEqual(Laporan.objects.count(), 1)

    def test_buat_tanpa_periode_ditolak(self):
        response = self.client.post(BASE, {"judul": "x"}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertIn("periode_mulai", response.json()["errors"])

    def test_buat_gagal_hitung_tidak_menyimpan_apa_pun(self):
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_GAGAL), self.assertLogs(
            "laporan.api", "ERROR"
        ):
            response = self.client.post(BASE, self.payload(), format="json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(Laporan.objects.count(), 1)

    @override_settings(LAPORAN_AGGREGATOR="")
    def test_buat_tanpa_sumber_data_menjadi_draf(self):
        response = self.client.post(BASE, self.payload(), format="json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["status"], "draf")
        self.assertIsNone(response.json()["total_porsi"])

    # --- ubah --------------------------------------------------------------

    def siapkan_laporan_siap(self):
        response = self.client.post(BASE, self.payload(), format="json")
        return response.json()["id"]

    def test_ubah_judul_dan_catatan_mempertahankan_hasil(self):
        pk = self.siapkan_laporan_siap()
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_B):
            response = self.client.patch(
                self.detail(pk), {"judul": "Judul Baru", "catatan": "Revisi"}, format="json"
            )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["judul"], "Judul Baru")
        self.assertEqual(data["catatan"], "Revisi")
        self.assertEqual(data["total_porsi"], 25)

    def test_put_tanpa_field_lain_tidak_mengosongkan_data(self):
        pk = self.siapkan_laporan_siap()
        response = self.client.put(self.detail(pk), {"judul": "Hanya Judul"}, format="json")
        self.assertEqual(response.status_code, 200)
        laporan = Laporan.objects.get(pk=pk)
        self.assertEqual(laporan.judul, "Hanya Judul")
        self.assertEqual(laporan.catatan, "Catatan")
        self.assertEqual(laporan.periode_mulai, date(2026, 11, 1))

    def test_ubah_periode_menghitung_ulang(self):
        pk = self.siapkan_laporan_siap()
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_B):
            response = self.client.patch(
                self.detail(pk), {"periode_selesai": "2026-11-15"}, format="json"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_porsi"], 99)

    def test_ubah_periode_gagal_hitung_tidak_menyimpan_perubahan(self):
        pk = self.siapkan_laporan_siap()
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_GAGAL), self.assertLogs(
            "laporan.api", "ERROR"
        ):
            response = self.client.patch(
                self.detail(pk), {"periode_selesai": "2026-11-15"}, format="json"
            )
        self.assertEqual(response.status_code, 503)
        laporan = Laporan.objects.get(pk=pk)
        self.assertEqual(laporan.periode_selesai, date(2026, 11, 30))
        self.assertEqual(laporan.total_porsi, 25)

    @override_settings(LAPORAN_AGGREGATOR="")
    def test_ubah_periode_tanpa_sumber_data_mengosongkan_hasil(self):
        laporan = Laporan.objects.create(
            judul="Siap",
            periode_mulai=date(2026, 9, 1),
            periode_selesai=date(2026, 9, 30),
            dibuat_oleh=self.admin,
            status=Laporan.Status.SIAP,
            total_porsi=5,
            jumlah_donor=1,
            jumlah_penerima=1,
            dihitung_pada="2026-10-01T00:00:00Z",
        )
        response = self.client.patch(
            self.detail(laporan.pk), {"periode_selesai": "2026-09-15"}, format="json"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "draf")
        self.assertIsNone(response.json()["total_porsi"])

    def test_ubah_data_tidak_valid_ditolak(self):
        response = self.client.patch(
            self.detail(), {"periode_selesai": "2026-09-01"}, format="json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("periode_selesai", response.json()["errors"])

    def test_ubah_tidak_ditemukan(self):
        self.assertEqual(
            self.client.patch(self.detail(9999), {"judul": "x"}, format="json").status_code,
            404,
        )

    # --- hitung ulang ------------------------------------------------------

    def test_hitung_ulang_mengambil_data_terbaru(self):
        pk = self.siapkan_laporan_siap()
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_B):
            response = self.client.post(f"{self.detail(pk)}hitung-ulang/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["total_porsi"], 99)

    def test_hitung_ulang_gagal_mempertahankan_hasil_lama(self):
        pk = self.siapkan_laporan_siap()
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_GAGAL), self.assertLogs(
            "laporan.api", "ERROR"
        ):
            response = self.client.post(f"{self.detail(pk)}hitung-ulang/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(Laporan.objects.get(pk=pk).total_porsi, 25)

    @override_settings(LAPORAN_AGGREGATOR="")
    def test_hitung_ulang_tanpa_sumber_data_503(self):
        with self.assertLogs("laporan.api", "ERROR"):
            response = self.client.post(f"{self.detail()}hitung-ulang/")
        self.assertEqual(response.status_code, 503)

    def test_hitung_ulang_tidak_ditemukan(self):
        self.assertEqual(
            self.client.post(f"{self.detail(9999)}hitung-ulang/").status_code, 404
        )

    # --- pratinjau ---------------------------------------------------------

    def test_pratinjau_tidak_menyimpan_laporan(self):
        response = self.client.get(
            f"{BASE}pratinjau/?periode_mulai=2026-11-01&periode_selesai=2026-11-30"
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"total_porsi": 25, "jumlah_donor": 1, "jumlah_penerima": 7, "jumlah_klaim": 9},
        )
        self.assertEqual(Laporan.objects.count(), 1)

    def test_pratinjau_parameter_tidak_valid(self):
        response = self.client.get(f"{BASE}pratinjau/?periode_mulai=ngawur")
        self.assertEqual(response.status_code, 400)

    def test_pratinjau_gagal_503(self):
        with self.settings(LAPORAN_AGGREGATOR=PROVIDER_GAGAL), self.assertLogs(
            "laporan.api", "WARNING"
        ):
            response = self.client.get(
                f"{BASE}pratinjau/?periode_mulai=2026-11-01&periode_selesai=2026-11-30"
            )
        self.assertEqual(response.status_code, 503)

    # --- hapus -------------------------------------------------------------

    def test_hapus(self):
        response = self.client.delete(self.detail())
        self.assertEqual(response.status_code, 204)
        self.assertFalse(Laporan.objects.filter(pk=self.laporan.pk).exists())

    def test_hapus_tidak_ditemukan(self):
        self.assertEqual(self.client.delete(self.detail(9999)).status_code, 404)


@override_settings(
    ROOT_URLCONF="pts_project.urls",
    LAPORAN_AGGREGATOR="laporan.klaim_adapter.agregasi",
)
class LaporanApiDenganDataKlaimTests(TestCase):
    """Satu jalur lengkap dengan agregator asli: klaim picked_up -> laporan."""

    @classmethod
    def setUpTestData(cls):
        User = get_user_model()
        cls.admin = User.objects.create_user(username="admin-klaim", is_staff=True)
        donor = User.objects.create_user(username="donor-klaim")
        penerima = User.objects.create_user(username="penerima-klaim")
        diambil = datetime(2026, 11, 10, 12, tzinfo=REPORT_TIME_ZONE)

        def klaim(**overrides):
            return Claim.objects.create(
                **{
                    "recipient": penerima,
                    "donor": donor,
                    "donation_id": 1,
                    "food_name": "Nasi",
                    "donor_name": "Donor",
                    "pickup_location": "Kampus",
                    "pickup_deadline": diambil + timedelta(hours=1),
                    "pickup_time": diambil,
                    "expires_at": diambil + timedelta(hours=1),
                    "portions": 3,
                    "status": ClaimStatus.PICKED_UP,
                    "picked_up_at": diambil,
                    **overrides,
                }
            )

        klaim()
        klaim(portions=2, status=ClaimStatus.PENDING, picked_up_at=None)

    def test_buat_laporan_hanya_menghitung_klaim_yang_sudah_diambil(self):
        client = APIClient()
        client.force_login(self.admin)
        response = client.post(
            BASE,
            {"periode_mulai": "2026-11-01", "periode_selesai": "2026-11-30"},
            format="json",
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["total_porsi"], 3)
        self.assertEqual(data["jumlah_donor"], 1)
        self.assertEqual(data["jumlah_penerima"], 1)
        self.assertEqual(data["jumlah_klaim"], 1)
        self.assertEqual(data["rincian_donor"][0]["total_porsi"], 3)
