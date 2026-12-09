"""Session endpoints for mobile; Django's CSRF middleware applies."""
import json

from django.contrib.auth import authenticate, login as auth_login, logout as auth_logout
from django.http import JsonResponse
from django.middleware.csrf import get_token
from django.db import transaction

from laporan.permissions import is_admin

from .forms import DaftarDonorForm, DaftarPenerimaForm, ProfilDonorForm, ProfilPenerimaForm
from django.views.decorators.http import require_GET, require_POST, require_http_methods

from .models import ProfilDonor, ProfilPenerima


def profile_data(user):
    admin_role = 'admin' if is_admin(user) else None
    donor = ProfilDonor.objects.filter(user=user).first()
    penerima = ProfilPenerima.objects.filter(user=user).first()
    if donor:
        return {'username': user.username, 'role': admin_role or 'donor', 'profile': {
            name: getattr(donor, name) for name in ('id', 'nama_unit', 'jenis', 'kontak', 'deskripsi', 'alamat', 'latitude', 'longitude', 'terverifikasi')
        }}
    if penerima:
        return {'username': user.username, 'role': admin_role or 'penerima', 'profile': {
            name: getattr(penerima, name) for name in ('id', 'nama_lengkap', 'nim', 'fakultas', 'kontak', 'terverifikasi')
        }}
    return {'username': user.username, 'role': admin_role, 'profile': None}


def json_body(request):
    try:
        data = json.loads(request.body)
        return data if isinstance(data, dict) else None
    except (ValueError, UnicodeDecodeError):
        return None


@require_GET
def csrf(request):
    return JsonResponse({'csrfToken': get_token(request)})


@require_POST
def login(request):
    data = json_body(request)
    if data is None or not isinstance(data.get('username'), str) or not isinstance(data.get('password'), str):
        return JsonResponse({'error': 'Invalid JSON or credentials'}, status=400)
    user = authenticate(request, username=data['username'], password=data['password'])
    if user is None:
        return JsonResponse({'error': 'Invalid credentials'}, status=401)
    auth_login(request, user)
    return JsonResponse(profile_data(user))


@require_POST
def register(request):
    data = json_body(request)
    if data is None or data.get('role') not in ('donor', 'penerima'):
        return JsonResponse({'error': 'Invalid role or JSON'}, status=400)
    if any(not isinstance(value, str) for value in data.values()):
        return JsonResponse({'error': 'Invalid field types'}, status=400)
    role = data['role']
    form = (DaftarDonorForm if role == 'donor' else DaftarPenerimaForm)(data)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors.get_json_data()}, status=400)
    fields = ('nama_unit', 'jenis', 'kontak', 'deskripsi') if role == 'donor' else ('nama_lengkap', 'nim', 'fakultas', 'kontak')
    model = ProfilDonor if role == 'donor' else ProfilPenerima
    with transaction.atomic():
        user = form.save()
        model.objects.create(user=user, **{field: form.cleaned_data[field] for field in fields})
    auth_login(request, user)
    return JsonResponse(profile_data(user), status=201)


@require_POST
def logout(request):
    auth_logout(request)
    return JsonResponse({'success': True})


@require_http_methods(['GET', 'PATCH'])
def me(request):
    if not request.user.is_authenticated:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    if request.method == 'PATCH':
        data = json_body(request)
        if data is None:
            return JsonResponse({'error': 'Invalid JSON'}, status=400)
        donor = ProfilDonor.objects.filter(user=request.user).first()
        instance = donor or ProfilPenerima.objects.filter(user=request.user).first()
        if instance is None:
            return JsonResponse({'error': 'Profile not found'}, status=404)
        form_class = ProfilDonorForm if donor else ProfilPenerimaForm
        allowed = set(form_class.Meta.fields) - {'nim'}
        if set(data) - allowed or any(not isinstance(value, (str, int, float, type(None))) for value in data.values()):
            return JsonResponse({'error': 'Invalid or protected fields'}, status=400)
        values = {field: getattr(instance, field) for field in form_class.Meta.fields}
        values.update(data)
        form = form_class(values, instance=instance)
        if not form.is_valid():
            return JsonResponse({'errors': form.errors.get_json_data()}, status=400)
        form.save()
    return JsonResponse(profile_data(request.user))
