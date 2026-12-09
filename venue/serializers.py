"""Serializer untuk endpoint DRF modul Venue dan Lokasi."""
from rest_framework import serializers

from .models import Venue


class VenueSerializer(serializers.ModelSerializer):
    fakultas_display = serializers.CharField(source="get_fakultas_display", read_only=True)

    class Meta:
        model = Venue
        fields = [
            "id",
            "nama",
            "fakultas",
            "fakultas_display",
            "alamat",
            "latitude",
            "longitude",
            "deskripsi_akses",
            "dibuat_oleh",
            "dibuat_pada",
            "diubah_pada",
        ]
        # Pembuat dicatat server dari pengguna yang login, bukan dari isi request.
        read_only_fields = ["dibuat_oleh", "dibuat_pada", "diubah_pada"]

    def validate_nama(self, value):
        value = value.strip()
        if not value:
            raise serializers.ValidationError("Nama gedung wajib diisi.")
        return value

    def validate(self, attrs):
        # Constraint unik di database memakai Lower(nama), yang tidak dicek DRF.
        # Tanpa ini nama ganda berujung error 500, bukan 400.
        nama = attrs.get("nama", getattr(self.instance, "nama", None))
        fakultas = attrs.get("fakultas", getattr(self.instance, "fakultas", None))
        if nama and fakultas:
            duplikat = Venue.objects.filter(nama__iexact=nama, fakultas=fakultas)
            if self.instance is not None:
                duplikat = duplikat.exclude(pk=self.instance.pk)
            if duplikat.exists():
                raise serializers.ValidationError(
                    {"nama": "Venue dengan nama ini sudah ada di fakultas tersebut."}
                )
        return attrs
