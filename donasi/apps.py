from django.apps import AppConfig


class DonasiConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'donasi'

    def ready(self):
        from . import signals  # noqa: F401 - daftarkan aturan penghapusan Donasi.
