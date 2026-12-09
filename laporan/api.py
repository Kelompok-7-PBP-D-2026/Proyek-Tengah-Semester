"""Viewset DRF modul Laporan Dampak (dipakai aplikasi mobile Flutter).

Sebagian besar endpoint hanya untuk akun admin aktif (``is_staff`` atau
``is_superuser``), sama seperti halaman web. Pengecualiannya adalah
``GET /laporan/api/laporan/akses/`` dan ``GET /laporan/api/laporan/ringkasan/``
yang dapat dipanggil pengguna login mana pun (donor, penerima, maupun admin).

Masukan divalidasi oleh ``LaporanForm`` yang sama dengan halaman web, dan
aturan perhitungan (snapshot, hitung ulang, gagal tidak menimpa hasil lama)
mengikuti ``views.py``.

Endpoint (prefix ``/laporan/api/laporan/``):
    GET    /                  daftar, ?q=judul&status=draf|siap&page=&page_size=
    POST   /                  buat laporan lalu langsung dihitung
    GET    /<id>/             detail beserta rincian per donor
    PUT    /<id>/             ubah (sebagian field boleh); ganti periode = hitung ulang
    PATCH  /<id>/             sama dengan PUT
    DELETE /<id>/             hapus
    POST   /<id>/hitung-ulang/ ambil data klaim terbaru
    GET    /pratinjau/?periode_mulai=&periode_selesai=   angka tanpa menyimpan
    GET    /ringkasan/        ringkasan dampak tahun berjalan untuk semua pengguna login
    GET    /akses/            {"admin": true|false}
"""
from datetime import date
import logging

from django.db import transaction
from django.http import Http404
from django.utils import timezone
from rest_framework import permissions, status, viewsets
from rest_framework.decorators import action
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response

from .forms import FilterLaporanForm, LaporanForm, PeriodeLaporanForm
from .klaim_adapter import REPORT_TIME_ZONE
from .models import Laporan
from .permissions import is_admin
from .serializers import LaporanRingkasSerializer, LaporanSerializer
from .services import hitung_laporan, ringkasan_periode, sumber_terhubung
from .views import AGGREGATION_ERRORS

logger = logging.getLogger(__name__)

# Kolom yang boleh dikirim klien saat membuat atau mengubah laporan.
FIELD_MASUKAN = ("judul", "periode_mulai", "periode_selesai", "catatan")


class IsAdminAktif(permissions.BasePermission):
    message = "Hanya akun admin yang dapat mengelola laporan dampak."

    def has_permission(self, request, view):
        return is_admin(request.user)


class LaporanPagination(PageNumberPagination):
    page_size = 10
    page_size_query_param = "page_size"
    max_page_size = 50


def _errors_response(form):
    return Response(
        {"errors": form.errors.get_json_data()}, status=status.HTTP_400_BAD_REQUEST
    )


def _gagal_hitung(pesan):
    return Response({"detail": pesan}, status=status.HTTP_503_SERVICE_UNAVAILABLE)


def _ringkasan_payload(hasil):
    return {
        "total_porsi": hasil.total_porsi,
        "jumlah_donor": hasil.jumlah_donor,
        "jumlah_penerima": hasil.jumlah_penerima,
        "jumlah_klaim": hasil.jumlah_klaim,
    }


class LaporanViewSet(viewsets.GenericViewSet):
    permission_classes = [IsAdminAktif]
    pagination_class = LaporanPagination
    queryset = Laporan.objects.select_related("dibuat_oleh")
    lookup_value_regex = "[0-9]+"

    def get_serializer_class(self):
        return LaporanRingkasSerializer if self.action == "list" else LaporanSerializer

    def list(self, request):
        queryset = self.get_queryset()
        form = FilterLaporanForm(request.query_params)
        if not form.is_valid():
            return _errors_response(form)
        if form.cleaned_data["q"]:
            queryset = queryset.filter(judul__icontains=form.cleaned_data["q"])
        if form.cleaned_data["status"]:
            queryset = queryset.filter(status=form.cleaned_data["status"])
        page = self.paginate_queryset(queryset)
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def retrieve(self, request, pk=None):
        return Response(self.get_serializer(self.get_object()).data)

    def create(self, request):
        form = LaporanForm({k: request.data[k] for k in FIELD_MASUKAN if k in request.data})
        if not form.is_valid():
            return _errors_response(form)
        laporan = form.save(commit=False)
        laporan.dibuat_oleh = request.user
        try:
            with transaction.atomic():
                if sumber_terhubung():
                    hitung_laporan(laporan)
                else:
                    laporan.save()
        except AGGREGATION_ERRORS:
            logger.exception("Pembuatan laporan lewat API belum berhasil")
            return _gagal_hitung(
                "Data klaim belum dapat dihitung. Laporan belum disimpan; coba lagi."
            )
        return Response(
            self.get_serializer(laporan).data, status=status.HTTP_201_CREATED
        )

    def update(self, request, pk=None):
        with transaction.atomic():
            try:
                laporan = Laporan.objects.select_for_update().get(pk=pk)
            except Laporan.DoesNotExist:
                raise Http404
            period_lama = (laporan.periode_mulai, laporan.periode_selesai)
            # Field yang tidak dikirim tetap memakai nilai sekarang.
            data = {
                "judul": laporan.judul,
                "periode_mulai": laporan.periode_mulai.isoformat(),
                "periode_selesai": laporan.periode_selesai.isoformat(),
                "catatan": laporan.catatan,
            }
            data.update({k: request.data[k] for k in FIELD_MASUKAN if k in request.data})
            form = LaporanForm(data, instance=laporan)
            if not form.is_valid():
                return _errors_response(form)
            laporan = form.save(commit=False)
            berubah = period_lama != (laporan.periode_mulai, laporan.periode_selesai)
            try:
                with transaction.atomic():
                    if berubah and sumber_terhubung():
                        hitung_laporan(laporan)
                    else:
                        if berubah:
                            laporan.reset_hasil()
                        laporan.save()
            except AGGREGATION_ERRORS:
                logger.exception("Pembaruan laporan lewat API belum berhasil")
                return _gagal_hitung(
                    "Perhitungan belum berhasil. Perubahan belum disimpan dan "
                    "hasil sebelumnya tetap tersimpan."
                )
        return Response(self.get_serializer(laporan).data)

    def partial_update(self, request, pk=None):
        return self.update(request, pk=pk)

    def destroy(self, request, pk=None):
        self.get_object().delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=True, methods=["post"], url_path="hitung-ulang")
    def hitung_ulang(self, request, pk=None):
        try:
            with transaction.atomic():
                try:
                    laporan = Laporan.objects.select_for_update().get(pk=pk)
                except Laporan.DoesNotExist:
                    raise Http404
                hitung_laporan(laporan)
        except AGGREGATION_ERRORS:
            logger.exception("Hitung ulang laporan lewat API belum berhasil")
            return _gagal_hitung(
                "Perhitungan belum berhasil. Hasil sebelumnya tetap tersimpan."
            )
        return Response(self.get_serializer(laporan).data)

    @action(detail=False, methods=["get"])
    def pratinjau(self, request):
        form = PeriodeLaporanForm(request.query_params)
        if not form.is_valid():
            return _errors_response(form)
        try:
            hasil = ringkasan_periode(**form.cleaned_data)
        except AGGREGATION_ERRORS:
            logger.warning("Pratinjau laporan lewat API belum tersedia", exc_info=True)
            return _gagal_hitung("Pratinjau belum tersedia. Silakan coba lagi.")
        return Response(_ringkasan_payload(hasil))

    @action(
        detail=False,
        methods=["get"],
        permission_classes=[permissions.IsAuthenticated],
    )
    def ringkasan(self, request):
        year = timezone.localdate(timezone=REPORT_TIME_ZONE).year
        periode_mulai = date(year, 1, 1)
        periode_selesai = date(year, 12, 31)
        try:
            hasil = ringkasan_periode(periode_mulai, periode_selesai)
        except AGGREGATION_ERRORS:
            logger.warning("Ringkasan dampak lewat API belum tersedia", exc_info=True)
            return _gagal_hitung("Ringkasan dampak belum tersedia. Silakan coba lagi.")
        return Response(
            {
                "periode_mulai": periode_mulai.isoformat(),
                "periode_selesai": periode_selesai.isoformat(),
                **_ringkasan_payload(hasil),
            }
        )

    @action(
        detail=False,
        methods=["get"],
        permission_classes=[permissions.IsAuthenticated],
    )
    def akses(self, request):
        return Response({"admin": is_admin(request.user)})
