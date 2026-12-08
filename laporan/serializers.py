"""Serializer untuk endpoint DRF modul Laporan Dampak.

Dua bentuk keluaran:
- ``LaporanRingkasSerializer`` untuk daftar (tanpa ``rincian_donor`` agar ringan).
- ``LaporanSerializer`` untuk detail (lengkap dengan ``rincian_donor``).

Masukan (buat/ubah) tidak lewat serializer, tetapi lewat ``LaporanForm`` yang
sama dengan halaman web, supaya aturan validasi dan judul otomatis identik.
"""
from rest_framework import serializers

from .models import Laporan


class LaporanRingkasSerializer(serializers.ModelSerializer):
    dibuat_oleh = serializers.CharField(source="dibuat_oleh.username", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = Laporan
        fields = [
            "id",
            "judul",
            "periode_mulai",
            "periode_selesai",
            "catatan",
            "status",
            "status_label",
            "total_porsi",
            "jumlah_donor",
            "jumlah_penerima",
            "jumlah_klaim",
            "dibuat_oleh",
            "dihitung_pada",
            "dibuat_pada",
            "diperbarui_pada",
        ]
        read_only_fields = fields


class LaporanSerializer(LaporanRingkasSerializer):
    class Meta(LaporanRingkasSerializer.Meta):
        fields = [*LaporanRingkasSerializer.Meta.fields, "rincian_donor"]
        read_only_fields = fields
