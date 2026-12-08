"""Serializer untuk endpoint DRF modul Donasi Makanan."""
from rest_framework import serializers
from django.utils import timezone
from django.urls import reverse
from django.utils.functional import cached_property

from .models import Donasi
from .permissions import is_donor
from venue.models import Venue


class DonasiSerializer(serializers.ModelSerializer):
    """Serialisasi donasi; status dihitung ulang karena bukan field DB."""

    status = serializers.CharField(read_only=True)
    status_tampilan = serializers.CharField(read_only=True)
    foto_url = serializers.SerializerMethodField()
    can_edit = serializers.SerializerMethodField()
    porsi_diklaim = serializers.SerializerMethodField()
    total_porsi = serializers.SerializerMethodField()
    nama_donor = serializers.SerializerMethodField()
    jenis_donor = serializers.SerializerMethodField()
    jumlah_klaim_aktif = serializers.SerializerMethodField()

    class Meta:
        model = Donasi
        fields = [
            "id",
            "donor",
            "nama",
            "jumlah_porsi",
            "porsi_diklaim",
            "jumlah_klaim_aktif",
            "total_porsi",
            "nama_donor",
            "jenis_donor",
            "lokasi",
            "waktu_tersedia",
            "waktu_akhir_pengambilan",
            "foto",
            "foto_url",
            "catatan",
            "status",
            "status_tampilan",
            "can_edit",
            "dibuat_pada",
            "diperbarui_pada",
        ]
        read_only_fields = [
            "donor",
            "foto_url",
            "status",
            "status_tampilan",
            "can_edit",
            "dibuat_pada",
            "diperbarui_pada",
        ]

    def get_jumlah_klaim_aktif(self, obj):
        if hasattr(obj, "jumlah_klaim_aktif"):
            return obj.jumlah_klaim_aktif
        from klaim.models import Claim, ClaimStatus
        return Claim.objects.filter(donation_id=obj.pk, status=ClaimStatus.PENDING).count()

    def get_porsi_diklaim(self, obj):
        # Viewset menghitung dengan satu query agar daftar tidak N+1.
        if hasattr(obj, "porsi_diklaim"):
            return obj.porsi_diklaim
        from django.db.models import Sum
        from klaim.models import Claim, ClaimStatus
        return Claim.objects.filter(
            donation_id=obj.pk, status__in=[ClaimStatus.PENDING, ClaimStatus.PICKED_UP]
        ).aggregate(total=Sum("portions"))["total"] or 0

    def get_total_porsi(self, obj):
        # Total saat ini = stok tersisa + porsi yang masih/selesai diklaim.
        return obj.jumlah_porsi + self.get_porsi_diklaim(obj)

    # Nama dan jenis berasal dari profil donor; akun tanpa profil menghasilkan null.
    def get_nama_donor(self, obj):
        profile = getattr(obj.donor, "profil_donor", None)
        return profile.nama_unit if profile else None

    def get_jenis_donor(self, obj):
        profile = getattr(obj.donor, "profil_donor", None)
        return profile.get_jenis_display() if profile else None

    def get_foto_url(self, obj):
        if not obj.foto:
            return None
        return reverse('donasi:foto', args=[obj.pk])

    @cached_property
    def _request_is_donor(self):
        request = self.context.get("request")
        return bool(request and is_donor(request.user))

    def get_can_edit(self, obj):
        request = self.context.get("request")
        return bool(self._request_is_donor and obj.donor_id == request.user.id)

    def validate_nama(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Nama makanan wajib diisi.")
        return value

    def validate_lokasi(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Lokasi pengambilan wajib diisi.")
        if not Venue.objects.filter(nama=value).exists():
            raise serializers.ValidationError("Pilih lokasi pengambilan yang tersedia.")
        return value

    def validate_foto(self, value):
        if value.size > 5 * 1024 * 1024:
            raise serializers.ValidationError('Ukuran foto maksimal 5 MB.')
        if value.image.format not in {'JPEG', 'PNG'}:
            raise serializers.ValidationError('Gunakan foto berformat JPG atau PNG.')
        value.name = 'foto.jpg' if value.image.format == 'JPEG' else 'foto.png'
        return value

    # PATCH boleh hanya mengirim sebagian field: sisanya diambil dari instance.
    def validate(self, attrs):
        instance = self.instance
        start = attrs.get("waktu_tersedia", getattr(instance, "waktu_tersedia", None))
        end = attrs.get(
            "waktu_akhir_pengambilan",
            getattr(instance, "waktu_akhir_pengambilan", None),
        )
        if instance is None and attrs.get('jumlah_porsi') == 0:
            raise serializers.ValidationError({'jumlah_porsi': 'Stok donasi baru harus minimal 1 porsi.'})
        if start and end and end <= start:
            raise serializers.ValidationError(
                {"waktu_akhir_pengambilan": "Akhir pengambilan harus setelah waktu mulai pengambilan."}
            )
        if end and end <= timezone.now():
            raise serializers.ValidationError({'waktu_akhir_pengambilan': 'Akhir pengambilan harus di masa depan.'})
        return attrs
