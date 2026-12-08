"""Jaga penghapusan Donasi dan Klaim terkait dalam transaksi yang sama."""
from django.db.models.signals import pre_delete
from django.dispatch import receiver

from klaim.models import Claim
from .models import Donasi


@receiver(pre_delete, sender=Donasi, dispatch_uid="donasi_delete_related_claims")
def delete_related_claims(sender, instance, using, **kwargs):
    # Collector Django sudah membuka transaksi sebelum memanggil pre_delete.
    # Kunci yang sama dengan create_claim mencegah klaim baru masuk saat dihapus.
    sender.objects.using(using).select_for_update().filter(pk=instance.pk).first()
    Claim.objects.using(using).filter(donation_id=instance.pk).delete()
