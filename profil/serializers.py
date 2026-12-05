"""Serializer untuk endpoint DRF modul Profil Pengguna."""
from rest_framework import serializers

from .models import ProfilDonor, ProfilPenerima


class ProfilDonorSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfilDonor
        fields = ("id", "nama_unit", "jenis", "deskripsi", "alamat", "latitude", "longitude", "terverifikasi")


class ProfilPenerimaSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProfilPenerima
        fields = "__all__"
