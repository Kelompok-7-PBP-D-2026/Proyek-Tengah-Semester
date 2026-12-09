"""Viewset DRF modul Venue dan Lokasi.

Baca (GET) terbuka untuk umum. Tulis (POST/PUT/PATCH/DELETE) hanya untuk admin
dan donor, aturan yang sama dengan halaman web (venue/permissions.py).
Hapus venue ditolak bila masih ada donasi aktif (venue/integrations.py).
"""
from rest_framework import permissions, status, viewsets
from rest_framework.response import Response

from . import integrations
from .models import Venue
from .permissions import can_manage_venue
from .serializers import VenueSerializer


class IsVenueManagerOrReadOnly(permissions.BasePermission):
    message = "Hanya admin dan donor yang dapat mengelola venue."

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return can_manage_venue(request.user)


class VenueViewSet(viewsets.ModelViewSet):
    queryset = Venue.objects.all()
    serializer_class = VenueSerializer
    permission_classes = [IsVenueManagerOrReadOnly]

    def perform_create(self, serializer):
        serializer.save(dibuat_oleh=self.request.user)

    def destroy(self, request, *args, **kwargs):
        venue = self.get_object()
        aktif = integrations.jumlah_donasi_aktif(venue)
        if aktif:
            return Response(
                {"detail": f"Ada {aktif} donasi aktif di venue ini. Pindahkan lokasinya dulu."},
                status=status.HTTP_409_CONFLICT,
            )
        return super().destroy(request, *args, **kwargs)
