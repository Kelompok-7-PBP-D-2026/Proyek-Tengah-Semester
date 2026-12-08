"""Viewset DRF modul Donasi Makanan.

Donor membuat/menyunting donasi lewat halaman web; API ini dipakai
aplikasi mobile untuk menampilkan daftar/detail donasi. Penulisan
melalui API juga diizinkan dan donor di-set otomatis dari sesi.
"""
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from django.utils import timezone
from django.db.models import Count, IntegerField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Coalesce
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticatedOrReadOnly
from rest_framework.response import Response

from klaim.services import expire_overdue_claims
from klaim.models import Claim, ClaimStatus

from .models import Donasi
from .permissions import IsDonorOwnerOrReadOnly
from .serializers import DonasiSerializer

WIB = ZoneInfo("Asia/Jakarta")


class DonasiViewSet(viewsets.ModelViewSet):
    # ViewSet menyediakan operasi CRUD; permission tetap diperiksa di server.
    serializer_class = DonasiSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsDonorOwnerOrReadOnly]

    def list(self, request, *args, **kwargs):
        """Tolak tab Donasi Saya jika belum ada sesi pengguna."""
        if request.query_params.get("mine") == "1" and not request.user.is_authenticated:
            return Response(
                {"detail": "Masuk untuk melihat donasi sendiri."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        return super().list(request, *args, **kwargs)

    def get_queryset(self):
        """Samakan filter daftar mobile dengan daftar Donasi pada situs web."""
        # Stok Donasi dapat berubah ketika klaim yang melewati batas waktu kedaluwarsa.
        expire_overdue_claims()

        request = self.request
        now = timezone.now()
        # Klaim aktif sudah mengurangi stok; klaim yang diambil tetap dihitung.
        # Klaim dibatalkan/kedaluwarsa tidak dihitung karena stok dikembalikan.
        # Subquery menghitung klaim per donasi dalam query daftar/detail, bukan per kartu.
        claimed = (
            Claim.objects.filter(
                donation_id=OuterRef("pk"),
                status__in=[ClaimStatus.PENDING, ClaimStatus.PICKED_UP],
            )
            .order_by()
            .values("donation_id")
            .annotate(total=Sum("portions"))
            .values("total")
        )
        active_claims = (
            Claim.objects.filter(donation_id=OuterRef("pk"), status=ClaimStatus.PENDING)
            .order_by().values("donation_id").annotate(total=Count("pk")).values("total")
        )
        queryset = (
            Donasi.objects.select_related("donor", "donor__profil_donor")
            .annotate(porsi_diklaim=Coalesce(Subquery(claimed, output_field=IntegerField()), Value(0)))
            .annotate(jumlah_klaim_aktif=Coalesce(
                Subquery(active_claims, output_field=IntegerField()), Value(0)
            ))
            .order_by("-dibuat_pada", "-pk")
        )
        # Filter daftar tidak boleh menyembunyikan detail atau menghalangi
        # pemilik mengelola donasi yang sudah lewat.
        if self.action != "list":
            return queryset
        mine = request.query_params.get("mine") == "1"

        if mine:
            queryset = queryset.filter(donor=request.user)
        else:
            queryset = queryset.filter(waktu_akhir_pengambilan__gt=now)

        query = request.query_params.get("q", "").strip()[:140]
        if query:
            queryset = queryset.filter(nama__icontains=query)

        location = request.query_params.get("lokasi", "").strip()[:200]
        if location:
            queryset = queryset.filter(lokasi=location)

        status = request.query_params.get("status", "")
        if status == Donasi.Status.TERSEDIA:
            queryset = queryset.filter(
                jumlah_porsi__gt=0,
                waktu_akhir_pengambilan__gt=now,
            )
        elif status == Donasi.Status.HABIS:
            queryset = queryset.filter(jumlah_porsi=0)

        start, end = _time_range(request.query_params.get("waktu", ""), now)
        if start and end:
            queryset = queryset.filter(
                waktu_tersedia__lt=end,
                waktu_akhir_pengambilan__gt=start,
            )

        return queryset

    # Pemilik diambil dari sesi login, bukan dipercaya dari input klien.
    def perform_create(self, serializer):
        serializer.save(donor=self.request.user)


def _time_range(value, now):
    """Mengubah filter waktu mobile menjadi rentang waktu berzona WIB."""
    today = timezone.localdate(now, WIB)
    if value == "hari_ini":
        start_date, end_date = today, today + timedelta(days=1)
    elif value == "besok":
        start_date = today + timedelta(days=1)
        end_date = start_date + timedelta(days=1)
    elif value == "pekan_ini":
        start_date = today
        end_date = today + timedelta(days=7 - today.weekday())
    else:
        return None, None

    return (
        datetime.combine(start_date, time.min, tzinfo=WIB),
        datetime.combine(end_date, time.min, tzinfo=WIB),
    )
