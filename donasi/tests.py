from datetime import datetime, time, timedelta
import json
from io import BytesIO
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext
from django.templatetags.static import static
from django.urls import reverse
from django.utils import timezone
from PIL import Image
from rest_framework.test import APIClient

from klaim.models import Claim, ClaimStatus
from profil.models import Fakultas, JenisDonor, ProfilDonor, ProfilPenerima
from venue.models import UnitVenue, Venue

from .forms import DonasiForm
from .models import Donasi
from .serializers import DonasiSerializer


class DonasiTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.owner = User.objects.create_user(
            username="donor",
            password="password123",
        )
        self.other_donor = User.objects.create_user(
            username="donor_lain",
            password="password123",
        )
        self.recipient = User.objects.create_user(
            username="penerima",
            password="password123",
        )
        ProfilDonor.objects.create(
            user=self.owner,
            nama_unit="Donor Uji",
            jenis=JenisDonor.PANITIA,
            kontak="donor@test.com",
        )
        ProfilDonor.objects.create(
            user=self.other_donor,
            nama_unit="Donor Lain",
            jenis=JenisDonor.KANTIN,
            kontak="lain@test.com",
        )
        ProfilPenerima.objects.create(
            user=self.recipient,
            nama_lengkap="Penerima Uji",
            nim="2600000001",
            fakultas=Fakultas.FASILKOM,
            kontak="penerima@test.com",
        )
        self.venue_fasilkom = Venue.objects.create(
            nama="Fasilkom UI",
            fakultas=UnitVenue.FASILKOM,
            latitude="-6.364100",
            longitude="106.827200",
        )
        self.venue_balairung = Venue.objects.create(
            nama="Balairung UI",
            fakultas=UnitVenue.KAMPUS,
            latitude="-6.368200",
            longitude="106.826600",
        )
        self.start = timezone.now().replace(second=0, microsecond=0) + timedelta(hours=1)
        self.item = self.create_donation()
        self.api_client = APIClient()

    def create_donation(self, **changes):
        """Membuat Donasi uji dengan nilai default yang dapat dioverride."""
        data = {
            "donor": self.owner,
            "nama": "Nasi ayam",
            "jumlah_porsi": 20,
            "lokasi": "Fasilkom UI",
            "waktu_tersedia": self.start,
            "waktu_akhir_pengambilan": self.start + timedelta(hours=3),
        }
        data.update(changes)
        return Donasi.objects.create(**data)

    def form_data(self, **changes):
        """Membuat data POST valid untuk pengujian form Donasi."""
        wib = ZoneInfo("Asia/Jakarta")
        data = {
            "nama": "Roti seminar",
            "jumlah_porsi": 12,
            "lokasi": "Balairung UI",
            "waktu_tersedia": timezone.localtime(self.start, wib).strftime("%Y-%m-%dT%H:%M"),
            "waktu_akhir_pengambilan": timezone.localtime(
                self.start + timedelta(hours=2), wib
            ).strftime("%Y-%m-%dT%H:%M"),
            "catatan": "Bawa wadah sendiri.",
        }
        data.update(changes)
        return data

    def create_claim(self, status, portions):
        """Membuat Klaim uji yang terhubung ke Donasi utama."""
        return Claim.objects.create(
            recipient=self.recipient,
            donor=self.owner,
            donation_id=self.item.pk,
            food_name=self.item.nama,
            donor_name="Donor Uji",
            pickup_location=self.item.lokasi,
            pickup_deadline=self.item.waktu_akhir_pengambilan,
            portions=portions,
            pickup_time=self.start + timedelta(hours=1),
            expires_at=self.start + timedelta(hours=2),
            status=status,
        )

    def image_upload(self, image_format, filename="foto.png"):
        """Membuat file gambar kecil di memori tanpa menulis file uji ke media."""
        buffer = BytesIO()
        Image.new("RGB", (2, 2), "green").save(buffer, format=image_format)
        return SimpleUploadedFile(
            filename,
            buffer.getvalue(),
            content_type="image/png",
        )

    def drf_payload(self, **changes):
        """Payload JSON valid untuk endpoint DRF Donasi."""
        data = {
            "nama": "Roti seminar",
            "jumlah_porsi": 12,
            "lokasi": "Balairung UI",
            "waktu_tersedia": self.start.isoformat(),
            "waktu_akhir_pengambilan": (self.start + timedelta(hours=2)).isoformat(),
            "catatan": "Bawa wadah sendiri.",
        }
        data.update(changes)
        return data

    # ===== CRUD dan validasi form =====

    # ===== API DRF mobile =====

    def test_drf_list_is_public_and_has_mobile_fields(self):
        response = self.api_client.get(reverse("donasi:api-donasi-list"))

        self.assertEqual(response.status_code, 200)
        self.assertIsInstance(response.data, list)
        item = response.data[0]
        self.assertEqual(item["nama"], self.item.nama)
        self.assertEqual(item["status_tampilan"], "Tersedia")
        self.assertIn("foto_url", item)
        self.assertFalse(item["can_edit"])

    def test_drf_delete_removes_all_related_claims_only(self):
        for claim_status in ClaimStatus.values:
            self.create_claim(claim_status, 1)
        other = self.create_donation(nama="Donasi lain")
        preserved = self.create_claim(ClaimStatus.CANCELLED, 1)
        preserved.donation_id = other.pk
        preserved.save(update_fields=["donation_id"])
        detail_url = reverse("donasi:api-donasi-detail", args=[self.item.pk])
        self.api_client.force_authenticate(user=self.owner)
        self.assertEqual(self.api_client.get(detail_url).data["jumlah_klaim_aktif"], 1)
        self.assertEqual(self.api_client.delete(detail_url).status_code, 204)
        self.assertFalse(Claim.objects.filter(donation_id=self.item.pk).exists())
        self.assertTrue(Claim.objects.filter(pk=preserved.pk).exists())

    def test_web_delete_also_removes_related_claims(self):
        self.create_claim(ClaimStatus.PENDING, 1)
        item_id = self.item.pk
        self.client.force_login(self.owner)
        response = self.client.post(reverse("donasi:hapus", args=[item_id]))
        self.assertEqual(response.status_code, 302)
        self.assertFalse(Claim.objects.filter(donation_id=item_id).exists())

    def test_queryset_delete_also_removes_related_claims(self):
        self.create_claim(ClaimStatus.PICKED_UP, 1)
        item_id = self.item.pk
        Donasi.objects.filter(pk=item_id).delete()
        self.assertFalse(Claim.objects.filter(donation_id=item_id).exists())

    def test_failed_donation_delete_rolls_back_claim_deletion(self):
        from django.db.models.signals import post_delete
        claim = self.create_claim(ClaimStatus.PENDING, 1)
        item_id = self.item.pk
        def fail_after_delete(**kwargs):
            raise RuntimeError("Uji rollback")
        post_delete.connect(fail_after_delete, sender=Donasi, weak=False)
        try:
            with self.assertRaises(RuntimeError):
                with transaction.atomic():
                    self.item.delete()
        finally:
            post_delete.disconnect(fail_after_delete, sender=Donasi)
        self.assertTrue(Donasi.objects.filter(pk=item_id).exists())
        self.assertTrue(Claim.objects.filter(pk=claim.pk).exists())

    def test_other_donor_cannot_delete_donation_or_its_claims(self):
        claim = self.create_claim(ClaimStatus.PENDING, 1)
        self.api_client.force_authenticate(user=self.other_donor)
        response = self.api_client.delete(reverse("donasi:api-donasi-detail", args=[self.item.pk]))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(Claim.objects.filter(pk=claim.pk).exists())

    def test_drf_detail_exposes_real_donor_and_portion_counts(self):
        self.create_claim(ClaimStatus.PENDING, 2)
        self.create_claim(ClaimStatus.PICKED_UP, 3)
        self.create_claim(ClaimStatus.CANCELLED, 3)
        self.create_claim(ClaimStatus.EXPIRED, 1)
        self.item.jumlah_porsi = 15
        self.item.save(update_fields=["jumlah_porsi"])

        response = self.api_client.get(reverse("donasi:api-donasi-detail", args=[self.item.pk]))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["jumlah_porsi"], 15)
        self.assertEqual(response.data["porsi_diklaim"], 5)
        self.assertEqual(response.data["total_porsi"], 20)
        self.assertEqual(response.data["nama_donor"], "Donor Uji")
        self.assertEqual(response.data["jenis_donor"], "Panitia Acara")

    def test_drf_detail_expired_claim_returns_stock(self):
        claim = self.create_claim(ClaimStatus.PENDING, 2)
        claim.expires_at = timezone.now() - timedelta(minutes=1)
        claim.save(update_fields=["expires_at"])
        self.item.jumlah_porsi = 18
        self.item.save(update_fields=["jumlah_porsi"])

        response = self.api_client.get(reverse("donasi:api-donasi-detail", args=[self.item.pk]))

        self.assertEqual(response.data["jumlah_porsi"], 20)
        self.assertEqual(response.data["porsi_diklaim"], 0)
        self.assertEqual(response.data["total_porsi"], 20)

    def test_drf_portion_counts_follow_claim_cancel_and_pickup(self):
        from django.db import transaction
        from klaim import services

        def detail():
            return self.api_client.get(reverse("donasi:api-donasi-detail", args=[self.item.pk])).data

        claim = services.create_claim(
            user=self.recipient, donation_id=self.item.pk, portions=2,
            pickup_time=self.start + timedelta(hours=1),
        )
        self.assertEqual((detail()["jumlah_porsi"], detail()["porsi_diklaim"], detail()["total_porsi"]), (18, 2, 20))
        with transaction.atomic():
            services.cancel_claim(Claim.objects.select_for_update().get(pk=claim.pk))
        self.assertEqual((detail()["jumlah_porsi"], detail()["porsi_diklaim"], detail()["total_porsi"]), (20, 0, 20))

        claim = services.create_claim(
            user=self.recipient, donation_id=self.item.pk, portions=3,
            pickup_time=self.start + timedelta(hours=1),
        )
        with transaction.atomic():
            services.verify_pickup(Claim.objects.select_for_update().get(pk=claim.pk), claim.pickup_code)
        data = detail()
        self.assertEqual((data["jumlah_porsi"], data["porsi_diklaim"], data["total_porsi"]), (17, 3, 20))

    def test_drf_detail_handles_donor_without_profile(self):
        self.owner.profil_donor.delete()
        response = self.api_client.get(reverse("donasi:api-donasi-detail", args=[self.item.pk]))
        self.assertIsNone(response.data["nama_donor"])
        self.assertIsNone(response.data["jenis_donor"])

    def test_drf_donor_role_query_does_not_grow_per_donation(self):
        for index in range(8):
            self.create_donation(nama=f"Makanan {index}")
        self.api_client.force_authenticate(user=self.owner)
        with CaptureQueriesContext(connection) as queries:
            response = self.api_client.get(reverse("donasi:api-donasi-list"))
        role_queries = [query for query in queries if 'profil_profildonor' in query['sql'].lower()]
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(len(response.data), 9)
        self.assertTrue(all(item['can_edit'] for item in response.data))
        # Satu query pemeriksaan role dan satu query daftar yang JOIN profil.
        self.assertEqual(len(role_queries), 2)

    @override_settings(CORS_ALLOWED_ORIGINS=["http://localhost:8080"])
    def test_drf_list_allows_local_flutter_web_origin(self):
        response = self.api_client.get(
            reverse("donasi:api-donasi-list"),
            HTTP_ORIGIN="http://localhost:8080",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response["Access-Control-Allow-Origin"],
            "http://localhost:8080",
        )

    def test_drf_list_filters_public_donations(self):
        now = timezone.now()
        today_item = self.create_donation(
            nama="Nasi hari ini",
            jumlah_porsi=5,
            waktu_tersedia=now - timedelta(minutes=30),
            waktu_akhir_pengambilan=now + timedelta(hours=2),
        )
        wib = ZoneInfo("Asia/Jakarta")
        tomorrow = timezone.localdate(now, wib) + timedelta(days=1)
        tomorrow_start = timezone.make_aware(
            datetime.combine(tomorrow, time(hour=10)), wib
        )
        tomorrow_item = self.create_donation(
            nama="Roti besok",
            lokasi="Balairung UI",
            waktu_tersedia=tomorrow_start,
            waktu_akhir_pengambilan=tomorrow_start + timedelta(hours=2),
        )
        out_of_stock = self.create_donation(
            nama="Donasi habis",
            jumlah_porsi=0,
            waktu_tersedia=now - timedelta(minutes=30),
            waktu_akhir_pengambilan=now + timedelta(hours=2),
        )
        expired = self.create_donation(
            nama="Donasi berakhir",
            waktu_tersedia=now - timedelta(hours=3),
            waktu_akhir_pengambilan=now - timedelta(hours=1),
        )
        list_url = reverse("donasi:api-donasi-list")

        search_response = self.api_client.get(list_url, {"q": "hari ini"})
        location_response = self.api_client.get(list_url, {"lokasi": "Balairung UI"})
        available_response = self.api_client.get(list_url, {"status": "tersedia"})
        out_of_stock_response = self.api_client.get(list_url, {"status": "habis"})
        today_response = self.api_client.get(list_url, {"waktu": "hari_ini"})
        tomorrow_response = self.api_client.get(list_url, {"waktu": "besok"})
        public_names = [item["nama"] for item in self.api_client.get(list_url).data]

        self.assertEqual([item["id"] for item in search_response.data], [today_item.pk])
        self.assertEqual([item["id"] for item in location_response.data], [tomorrow_item.pk])
        self.assertIn(today_item.pk, [item["id"] for item in available_response.data])
        self.assertNotIn(out_of_stock.pk, [item["id"] for item in available_response.data])
        self.assertEqual([item["id"] for item in out_of_stock_response.data], [out_of_stock.pk])
        self.assertIn(today_item.pk, [item["id"] for item in today_response.data])
        self.assertIn(tomorrow_item.pk, [item["id"] for item in tomorrow_response.data])
        self.assertNotIn(expired.nama, public_names)

    def test_drf_mine_filter_requires_login_and_only_returns_owner_items(self):
        expired_owner_item = self.create_donation(
            nama="Donasi lama pemilik",
            waktu_tersedia=timezone.now() - timedelta(hours=3),
            waktu_akhir_pengambilan=timezone.now() - timedelta(hours=1),
        )
        other_item = self.create_donation(
            donor=self.other_donor,
            nama="Donasi donor lain",
        )
        list_url = reverse("donasi:api-donasi-list")

        anonymous_response = self.api_client.get(list_url, {"mine": "1"})
        self.api_client.force_authenticate(user=self.owner)
        owner_response = self.api_client.get(list_url, {"mine": "1"})
        owner_ids = [item["id"] for item in owner_response.data]

        self.assertEqual(anonymous_response.status_code, 401)
        self.assertEqual(owner_response.status_code, 200)
        self.assertIn(self.item.pk, owner_ids)
        self.assertIn(expired_owner_item.pk, owner_ids)
        self.assertNotIn(other_item.pk, owner_ids)

    def test_drf_expired_detail_and_owner_edit_remain_accessible(self):
        item = self.create_donation(
            waktu_tersedia=timezone.now() - timedelta(hours=3),
            waktu_akhir_pengambilan=timezone.now() - timedelta(hours=1),
        )
        detail_url = reverse("donasi:api-donasi-detail", args=[item.pk])
        self.assertEqual(self.api_client.get(detail_url).status_code, 200)
        self.api_client.force_authenticate(user=self.owner)
        response = self.api_client.patch(detail_url, {"catatan": "Diperbarui", "waktu_akhir_pengambilan": (timezone.now() + timedelta(hours=1)).isoformat()}, format="json")
        self.assertEqual(response.status_code, 200)

    def test_drf_donor_can_create_its_own_donation(self):
        self.api_client.force_authenticate(user=self.owner)

        response = self.api_client.post(
            reverse("donasi:api-donasi-list"),
            self.drf_payload(donor=self.other_donor.pk),
            format="json",
        )

        self.assertEqual(response.status_code, 201)
        donation = Donasi.objects.get(pk=response.data["id"])
        self.assertEqual(donation.donor, self.owner)
        self.assertTrue(response.data["can_edit"])

    def test_drf_session_login_csrf_and_owner_crud(self):
        """Uji login Django, sesi dan CSRF sungguhan dalam database test terisolasi."""
        client = Client(enforce_csrf_checks=True)
        client.get(reverse('login'))
        csrf = client.cookies['csrftoken'].value
        login = client.post(reverse('login'), {'username': 'donor', 'password': 'password123'}, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(login.status_code, 302)
        csrf = client.cookies['csrftoken'].value
        list_url = reverse('donasi:api-donasi-list')
        body = json.dumps(self.drf_payload())

        denied = client.post(list_url, data=body, content_type='application/json')
        self.assertEqual(denied.status_code, 403)
        created = client.post(list_url, data=body, content_type='application/json', HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(created.status_code, 201)
        item_id = created.json()['id']
        self.assertEqual(Donasi.objects.get(pk=item_id).donor_id, self.owner.pk)
        mine = client.get(list_url, {'mine': '1'})
        self.assertIn(item_id, [item['id'] for item in mine.json()])

        detail_url = reverse('donasi:api-donasi-detail', args=[item_id])
        other = Client(enforce_csrf_checks=True)
        other.get(reverse('login'))
        other.post(reverse('login'), {'username': 'donor_lain', 'password': 'password123'}, HTTP_X_CSRFTOKEN=other.cookies['csrftoken'].value)
        other_csrf = other.cookies['csrftoken'].value
        forbidden = other.patch(detail_url, data=json.dumps({'nama': 'Tidak boleh'}), content_type='application/json', HTTP_X_CSRFTOKEN=other_csrf)
        self.assertEqual(forbidden.status_code, 403)
        updated = client.patch(detail_url, data=json.dumps({'nama': 'Roti baru'}), content_type='application/json', HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()['nama'], 'Roti baru')
        deleted = client.delete(detail_url, HTTP_X_CSRFTOKEN=csrf)
        self.assertEqual(deleted.status_code, 204)
        self.assertFalse(Donasi.objects.filter(pk=item_id).exists())

    def test_drf_recipient_cannot_create_donation(self):
        self.api_client.force_authenticate(user=self.recipient)

        response = self.api_client.post(
            reverse("donasi:api-donasi-list"),
            self.drf_payload(),
            format="json",
        )

        self.assertEqual(response.status_code, 403)

    def test_drf_validates_new_portions_and_past_deadlines(self):
        self.api_client.force_authenticate(user=self.owner)
        url = reverse('donasi:api-donasi-list')
        zero = self.api_client.post(url, self.drf_payload(jumlah_porsi=0), format='json')
        past_end = timezone.now() - timedelta(hours=1)
        past = self.api_client.post(url, self.drf_payload(waktu_tersedia=(past_end - timedelta(hours=1)).isoformat(), waktu_akhir_pengambilan=past_end.isoformat()), format='json')
        self.assertEqual(zero.status_code, 400)
        self.assertIn('jumlah_porsi', zero.data)
        self.assertEqual(past.status_code, 400)
        self.assertIn('waktu_akhir_pengambilan', past.data)

    def test_drf_edit_allows_zero_portions(self):
        self.api_client.force_authenticate(user=self.owner)
        response = self.api_client.patch(reverse('donasi:api-donasi-detail', args=[self.item.pk]), {'jumlah_porsi': 0}, format='json')
        self.assertEqual(response.status_code, 200)

    def test_drf_photo_validation_matches_web_rules(self):
        good = DonasiSerializer(data={**self.drf_payload(), 'foto': self.image_upload('PNG')})
        gif = DonasiSerializer(data={**self.drf_payload(), 'foto': self.image_upload('GIF')})
        large_image = self.image_upload('PNG')
        large = SimpleUploadedFile('large.png', large_image.read() + b'\0' * (5 * 1024 * 1024), content_type='image/png')
        oversized = DonasiSerializer(data={**self.drf_payload(), 'foto': large})
        self.assertTrue(good.is_valid(), good.errors)
        self.assertFalse(gif.is_valid())
        self.assertIn('foto', gif.errors)
        self.assertFalse(oversized.is_valid())
        self.assertIn('foto', oversized.errors)

    def test_drf_donor_can_upload_photo_with_multipart(self):
        self.api_client.force_authenticate(user=self.owner)
        with TemporaryDirectory() as media_dir, override_settings(MEDIA_ROOT=media_dir):
            response = self.api_client.post(reverse('donasi:api-donasi-list'), {**self.drf_payload(), 'foto': self.image_upload('PNG')}, format='multipart')
            self.assertEqual(response.status_code, 201)
            self.assertEqual(response.data['foto_url'], reverse('donasi:foto', args=[response.data['id']]))
            self.assertTrue(Donasi.objects.get(pk=response.data['id']).foto.storage.exists(Donasi.objects.get(pk=response.data['id']).foto.name))
            photo_response = Client().get(response.data['foto_url'])
            self.assertEqual(photo_response.status_code, 200)
            self.assertEqual(photo_response['Content-Type'], 'image/png')
            self.assertTrue(b''.join(photo_response.streaming_content).startswith(b'\x89PNG'))
            photo_response.close()

    def test_drf_only_owner_can_update_or_delete_donation(self):
        detail_url = reverse("donasi:api-donasi-detail", args=[self.item.pk])
        self.api_client.force_authenticate(user=self.other_donor)

        update_response = self.api_client.patch(
            detail_url,
            {"nama": "Tidak boleh diubah"},
            format="json",
        )
        delete_response = self.api_client.delete(detail_url)

        self.assertEqual(update_response.status_code, 403)
        self.assertEqual(delete_response.status_code, 403)
        self.item.refresh_from_db()
        self.assertEqual(self.item.nama, "Nasi ayam")

    def test_drf_owner_can_update_and_serializer_validates_dates(self):
        detail_url = reverse("donasi:api-donasi-detail", args=[self.item.pk])
        self.api_client.force_authenticate(user=self.owner)

        update_response = self.api_client.patch(
            detail_url,
            {"nama": "Nasi ayam pedas"},
            format="json",
        )
        invalid_response = self.api_client.post(
            reverse("donasi:api-donasi-list"),
            self.drf_payload(waktu_akhir_pengambilan=self.start.isoformat()),
            format="json",
        )

        self.assertEqual(update_response.status_code, 200)
        self.assertEqual(update_response.data["nama"], "Nasi ayam pedas")
        self.assertEqual(invalid_response.status_code, 400)
        self.assertIn("waktu_akhir_pengambilan", invalid_response.data)

    def test_list_and_detail_pages_can_be_opened(self):
        list_response = self.client.get(reverse("donasi:daftar"))
        detail_response = self.client.get(self.item.get_absolute_url())

        self.assertEqual(list_response.status_code, 200)
        self.assertEqual(detail_response.status_code, 200)
        self.assertContains(list_response, self.item.nama)
        self.assertContains(detail_response, self.item.nama)

    def test_list_and_detail_load_donation_and_claim_scripts(self):
        """Script Donasi tidak boleh hilang saat script Klaim ikut dimuat."""
        list_response = self.client.get(reverse("donasi:daftar"))
        detail_response = self.client.get(self.item.get_absolute_url())

        for response in [list_response, detail_response]:
            self.assertContains(response, static("donasi/donasi.js"))
            self.assertContains(response, static("klaim/js/claim_popover.js"))

    def test_ajax_crud_uses_logged_in_donor(self):
        self.client.force_login(self.owner)

        create_response = self.client.post(
            reverse("donasi:buat"),
            self.form_data(),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(create_response.status_code, 201)
        donation = Donasi.objects.get(nama="Roti seminar")
        self.assertEqual(donation.donor, self.owner)

        edit_response = self.client.post(
            reverse("donasi:edit", args=[donation.pk]),
            self.form_data(nama="Roti sudah diedit"),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(edit_response.status_code, 200)
        donation.refresh_from_db()
        self.assertEqual(donation.nama, "Roti sudah diedit")

        delete_response = self.client.post(
            reverse("donasi:hapus", args=[donation.pk]),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(delete_response.status_code, 200)
        self.assertFalse(Donasi.objects.filter(pk=donation.pk).exists())

    def test_normal_form_submission_still_works_without_javascript(self):
        self.client.force_login(self.owner)
        response = self.client.post(reverse("donasi:buat"), self.form_data())

        self.assertEqual(response.status_code, 302)
        self.assertTrue(Donasi.objects.filter(nama="Roti seminar").exists())

    def test_only_donor_can_manage_donations(self):
        self.assertEqual(self.client.get(reverse("donasi:buat")).status_code, 302)

        self.client.force_login(self.recipient)
        self.assertEqual(self.client.get(reverse("donasi:buat")).status_code, 403)

        admin = get_user_model().objects.create_superuser(
            username="admin",
            password="password123",
        )
        self.client.force_login(admin)
        self.assertEqual(self.client.get(reverse("donasi:buat")).status_code, 403)

        self.client.force_login(self.other_donor)
        edit_url = reverse("donasi:edit", args=[self.item.pk])
        delete_url = reverse("donasi:hapus", args=[self.item.pk])
        self.assertEqual(self.client.get(edit_url).status_code, 404)
        self.assertEqual(self.client.post(delete_url).status_code, 404)

    def test_post_requests_need_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.owner)

        response = client.post(reverse("donasi:buat"), self.form_data())
        self.assertEqual(response.status_code, 403)

    def test_form_rejects_invalid_stock_and_time(self):
        self.client.force_login(self.owner)
        create_url = reverse("donasi:buat")

        invalid_stock = self.client.post(
            create_url,
            self.form_data(jumlah_porsi=0),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(invalid_stock.status_code, 400)
        self.assertIn("jumlah_porsi", invalid_stock.json()["errors"])

        same_time = self.form_data()
        same_time["waktu_akhir_pengambilan"] = same_time["waktu_tersedia"]
        invalid_time = self.client.post(
            create_url,
            same_time,
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(invalid_time.status_code, 400)
        self.assertIn("waktu_akhir_pengambilan", invalid_time.json()["errors"])

        past_time = self.form_data(
            waktu_tersedia="2020-01-01T10:00",
            waktu_akhir_pengambilan="2020-01-01T11:00",
        )
        invalid_past_time = self.client.post(
            create_url,
            past_time,
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(invalid_past_time.status_code, 400)
        self.assertIn(
            "waktu_akhir_pengambilan",
            invalid_past_time.json()["errors"],
        )

    def test_form_uses_registered_venue(self):
        self.client.force_login(self.owner)
        create_url = reverse("donasi:buat")

        response = self.client.get(create_url)
        self.assertContains(response, str(self.venue_fasilkom))
        self.assertContains(response, reverse("venue:daftar"))

        invalid_location = self.client.post(
            create_url,
            self.form_data(lokasi="Lokasi tidak terdaftar"),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(invalid_location.status_code, 400)
        self.assertIn("lokasi", invalid_location.json()["errors"])

    def test_form_checks_the_real_image_format(self):
        """Foto PNG diterima, sedangkan isi GIF yang diberi nama PNG ditolak."""
        valid_form = DonasiForm(
            data=self.form_data(),
            files={"foto": self.image_upload("PNG")},
        )
        self.assertTrue(valid_form.is_valid())
        self.assertEqual(valid_form.cleaned_data["foto"].name, "foto.png")

        invalid_form = DonasiForm(
            data=self.form_data(),
            files={"foto": self.image_upload("GIF")},
        )
        self.assertFalse(invalid_form.is_valid())
        self.assertIn("Gunakan foto berformat JPG atau PNG.", invalid_form.errors["foto"])

    # ===== Daftar, filter, dan pagination =====

    def test_search_location_and_status_filters(self):
        self.create_donation(
            donor=self.other_donor,
            nama="Roti",
            jumlah_porsi=0,
            lokasi="Balairung UI",
        )
        api_url = reverse("donasi:api_list")

        self.assertEqual(self.client.get(api_url, {"q": "nasi"}).json()["count"], 1)
        self.assertEqual(
            self.client.get(api_url, {"lokasi": "Balairung UI"}).json()["count"],
            1,
        )
        self.assertEqual(
            self.client.get(api_url, {"status": "habis"}).json()["count"],
            1,
        )

    def test_donasi_saya_only_shows_the_logged_in_owner(self):
        self.create_donation(donor=self.other_donor, nama="Milik donor lain")
        self.client.force_login(self.owner)

        response = self.client.get(reverse("donasi:api_list"), {"mine": "1"})
        names = [item["nama"] for item in response.json()["results"]]

        self.assertIn(self.item.nama, names)
        self.assertNotIn("Milik donor lain", names)

    def test_list_uses_pagination(self):
        for number in range(7):
            self.create_donation(nama=f"Donasi {number}")

        response = self.client.get(reverse("donasi:daftar"), {"page": 2})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context["page_obj"].number, 2)
        self.assertEqual(len(response.context["page_obj"]), 2)

    # ===== Interaktivitas HTMX pada daftar Donasi =====

    def test_htmx_filter_returns_only_results_partial(self):
        """Request HTMX cukup menerima kartu hasil, bukan seluruh halaman daftar."""
        response = self.client.get(
            reverse("donasi:daftar"),
            {"q": "Nasi"},
            HTTP_HX_REQUEST="true",
        )

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "donasi/partials/results.html")
        self.assertTemplateNotUsed(response, "donasi/daftar.html")
        self.assertContains(response, self.item.nama)

    def test_list_has_htmx_filter_and_pagination_controls(self):
        """Form filter dan link halaman harus memperbarui wadah hasil yang sama."""
        for number in range(7):
            self.create_donation(nama=f"Donasi HTMX {number}")

        response = self.client.get(reverse("donasi:daftar"))

        self.assertContains(response, 'hx-target="#donation-results"', count=4)
        self.assertContains(response, 'hx-push-url="true"', count=4)

    # ===== Hak akses dan keamanan respons =====

    def test_json_access_errors_have_clear_status_codes(self):
        """AJAX menerima 401 untuk anonim dan 403 untuk user yang bukan donor."""
        anonymous_response = self.client.get(
            reverse("donasi:buat"),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(anonymous_response.status_code, 401)

        self.client.force_login(self.recipient)
        recipient_response = self.client.get(
            reverse("donasi:buat"),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(recipient_response.status_code, 403)

    def test_private_list_requires_login_for_html_and_api(self):
        """Daftar milik sendiri tidak boleh dibaca oleh pengunjung anonim."""
        html_response = self.client.get(reverse("donasi:daftar"), {"mine": "1"})
        api_response = self.client.get(reverse("donasi:api_list"), {"mine": "1"})

        self.assertEqual(html_response.status_code, 302)
        self.assertTrue(html_response.url.startswith(f"{reverse('login')}?next="))
        self.assertEqual(api_response.status_code, 401)

    def test_manage_donation_uses_shared_login_page(self):
        """Pengunjung anonim diarahkan ke login bersama, bukan login khusus Donasi."""
        response = self.client.get(reverse("donasi:buat"))

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('donasi:buat')}",
        )

    def test_delete_confirmation_and_missing_photo_are_handled(self):
        """GET hapus menampilkan konfirmasi dan foto yang tidak ada menghasilkan 404."""
        self.client.force_login(self.owner)
        delete_response = self.client.get(
            reverse("donasi:hapus", args=[self.item.pk])
        )
        self.assertEqual(delete_response.status_code, 200)
        self.assertContains(delete_response, "Hapus donasi ini?")

        photo_url = reverse("donasi:foto", args=[self.item.pk])
        self.assertEqual(self.client.get(photo_url).status_code, 404)

        self.item.foto.name = "donasi/foto-tidak-ada.png"
        self.item.save(update_fields=["foto"])
        self.assertEqual(self.client.get(photo_url).status_code, 404)

    def test_json_hides_donor_from_anonymous_users(self):
        response = self.client.get(
            self.item.get_absolute_url(),
            HTTP_ACCEPT="application/json",
        )
        self.assertNotIn("donor", response.json())

        self.client.force_login(self.owner)
        response = self.client.get(
            self.item.get_absolute_url(),
            HTTP_ACCEPT="application/json",
        )
        self.assertEqual(response.json()["donor"]["id"], self.owner.pk)

    def test_stock_and_end_time_determine_the_status(self):
        self.item.jumlah_porsi = 0
        self.item.save()
        self.assertEqual(self.item.status_tampilan, "Habis")

        self.item.waktu_tersedia = timezone.now() - timedelta(hours=2)
        self.item.waktu_akhir_pengambilan = timezone.now() - timedelta(hours=1)
        self.item.save()
        self.assertEqual(self.item.status_tampilan, "Pengambilan selesai")

    # ===== Integrasi role, Klaim, dan Venue =====

    def test_navigation_is_different_for_donor_and_recipient(self):
        guest_html = self.client.get(reverse("donasi:daftar")).content.decode()
        self.assertIn(f'{reverse("profil:home")}#cara-kerja', guest_html)
        self.assertNotIn(">Dampak</a>", guest_html)

        self.client.force_login(self.owner)
        donor_response = self.client.get(reverse("donasi:daftar"))
        donor_html = donor_response.content.decode()
        self.assertTemplateUsed(donor_response, "header.html")
        self.assertTemplateUsed(donor_response, "footer.html")
        self.assertIn("Donasi saya", donor_html)
        self.assertIn("Klaim masuk", donor_html)
        self.assertIn(reverse("klaim:incoming_claim_list"), donor_html)
        self.assertNotIn(">Dampak</a>", donor_html)

        self.client.force_login(self.recipient)
        recipient_response = self.client.get(reverse("donasi:daftar"))
        recipient_html = recipient_response.content.decode()
        self.assertTemplateUsed(recipient_response, "header.html")
        self.assertIn("Cari makanan", recipient_html)
        self.assertIn("Klaim saya", recipient_html)
        self.assertIn(reverse("klaim:claim_list"), recipient_html)
        self.assertNotIn(">Dampak</a>", recipient_html)

    def test_claim_button_only_appears_for_available_recipient(self):
        claim_url = reverse("klaim:claim_create", args=[self.item.pk])

        self.client.force_login(self.recipient)
        response = self.client.get(reverse("donasi:daftar"))
        self.assertContains(response, claim_url)
        self.assertContains(response, "Klaim")
        self.assertEqual(self.client.get(claim_url).status_code, 200)

        self.item.jumlah_porsi = 0
        self.item.save()
        response = self.client.get(self.item.get_absolute_url())
        self.assertNotContains(response, "Klaim makanan")

        self.client.force_login(self.owner)
        response = self.client.get(reverse("donasi:daftar"))
        self.assertNotContains(response, claim_url)

    def test_only_owner_sees_the_edit_button(self):
        self.client.force_login(self.owner)
        self.create_donation(donor=self.other_donor, nama="Donasi donor lain")
        html = self.client.get(
            reverse("donasi:daftar"),
            HTTP_ACCEPT="application/json",
        ).json()["html"]

        self.assertIn(f"Edit donasi {self.item.nama}", html)
        self.assertNotIn("Edit donasi Donasi donor lain", html)
        self.assertEqual(html.count("donation-detail-link"), 2)

    def test_card_stock_badges_and_expired_status(self):
        self.client.force_login(self.owner)
        self.create_donation(nama="Stok habis", jumlah_porsi=0)
        self.create_donation(nama="Stok satu", jumlah_porsi=1)
        self.create_donation(nama="Stok lima", jumlah_porsi=5)
        self.create_donation(nama="Stok enam", jumlah_porsi=6)
        ended_at = timezone.now() - timedelta(hours=1)
        self.create_donation(
            nama="Donasi berakhir",
            jumlah_porsi=73,
            waktu_tersedia=ended_at - timedelta(hours=2),
            waktu_akhir_pengambilan=ended_at,
        )

        html = self.client.get(
            reverse("donasi:daftar"),
            {"mine": "1"},
            HTTP_ACCEPT="application/json",
        ).json()["html"]

        self.assertEqual(html.count("stock-empty"), 1)
        self.assertEqual(html.count("stock-low"), 2)
        self.assertEqual(html.count("stock-ended"), 1)
        self.assertIn("Habis", html)
        self.assertIn("Telah berakhir", html)
        self.assertNotIn(">73 porsi</span>", html)

    def test_detail_shows_portion_information(self):
        response = self.client.get(self.item.get_absolute_url())
        html = response.content.decode()

        self.assertEqual(response.status_code, 200)
        self.assertIn("Informasi porsi", html)
        self.assertIn("porsi diklaim", html)
        self.assertIn("porsi diambil", html)
        self.assertIn("porsi tersisa", html)
        self.assertIn(f"<strong>{self.item.jumlah_porsi}</strong>", html)
        self.assertContains(response, self.venue_fasilkom.get_absolute_url())

    def test_detail_uses_claim_data_for_portion_information(self):
        self.create_claim(ClaimStatus.PENDING, 2)
        self.create_claim(ClaimStatus.PICKED_UP, 3)
        self.create_claim(ClaimStatus.CANCELLED, 1)
        self.create_claim(ClaimStatus.EXPIRED, 1)

        response = self.client.get(self.item.get_absolute_url())

        self.assertEqual(response.context["jumlah_diklaim"], 5)
        self.assertEqual(response.context["jumlah_diambil"], 3)

    def test_expired_claim_returns_stock_when_donations_are_opened(self):
        self.item.jumlah_porsi = 18
        self.item.save()
        claim = self.create_claim(ClaimStatus.PENDING, 2)
        claim.expires_at = timezone.now() - timedelta(minutes=1)
        claim.save()

        self.client.get(reverse("donasi:daftar"))
        claim.refresh_from_db()
        self.item.refresh_from_db()

        self.assertEqual(claim.status, ClaimStatus.EXPIRED)
        self.assertEqual(self.item.jumlah_porsi, 20)
