import json
from unittest.mock import patch

from django.test import Client, TestCase
from django.contrib.auth.models import User
from .models import ProfilDonor, ProfilPenerima


class MobileAuthTest(TestCase):
    def test_me_returns_admin_for_staff_and_superuser(self):
        for username, flags in [('staff', {'is_staff': True}), ('super', {'is_superuser': True})]:
            with self.subTest(username=username):
                user = User.objects.create_user(username, **flags)
                self.client.force_login(user)
                response = self.client.get('/api/auth/me/')
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {'username': username, 'role': 'admin', 'profile': None})
                self.assertEqual(self.client.get('/laporan/api/laporan/akses/').json(), {'admin': True})

    def test_admin_role_takes_precedence_over_donor_profile(self):
        user = User.objects.create_user('staff-donor', is_staff=True)
        donor = ProfilDonor.objects.create(user=user, nama_unit='Unit', jenis='kantin', kontak='mail')
        self.client.force_login(user)
        data = self.client.get('/api/auth/me/').json()
        self.assertEqual(data['role'], 'admin')
        self.assertEqual(data['profile']['id'], donor.pk)

    def test_registration_rolls_back_user_if_profile_creation_fails(self):
        data = {'role': 'donor', 'username': 'unit', 'password1': 'longsecret123!', 'password2': 'longsecret123!', 'nama_unit': 'Unit', 'jenis': 'kantin', 'kontak': 'mail'}
        with patch('profil.mobile_api.ProfilDonor.objects.create', side_effect=RuntimeError('failure')):
            with self.assertRaises(RuntimeError):
                self.client.post('/api/auth/register/', json.dumps(data), content_type='application/json')
        self.assertFalse(User.objects.filter(username='unit').exists())

    def test_anonymous_profile_apis_require_authentication(self):
        for url in ('/api/auth/me/', '/api/profil-donor/', '/api/profil-penerima/'):
            self.assertIn(self.client.get(url).status_code, (401, 403))

    def test_registration_rejects_non_string_password(self):
        data = {'role': 'donor', 'username': 'unit', 'password1': ['longsecret123!'], 'password2': ['longsecret123!'], 'nama_unit': 'Unit', 'jenis': 'kantin', 'kontak': 'mail'}
        response = self.client.post('/api/auth/register/', json.dumps(data), content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(User.objects.filter(username='unit').exists())

    def test_csrf_endpoint_sets_cookie_and_returns_token(self):
        client = Client(enforce_csrf_checks=True)
        response = client.get('/api/auth/csrf/')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['csrfToken'])
        self.assertIn('csrftoken', response.cookies)

    def test_login_requires_csrf_and_creates_session(self):
        user = User.objects.create_user('alice', password='strongpass123')
        ProfilDonor.objects.create(user=user, nama_unit='Unit', jenis='kantin', kontak='secret')
        client = Client(enforce_csrf_checks=True)
        payload = json.dumps({'username': 'alice', 'password': 'strongpass123'})
        self.assertEqual(client.post('/api/auth/login/', payload, content_type='application/json').status_code, 403)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        bad = client.post('/api/auth/login/', json.dumps({'username': 'alice', 'password': 'wrong'}), content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(bad.status_code, 401)
        response = client.post('/api/auth/login/', payload, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['role'], 'donor')
        me = client.get('/api/auth/me/').json()
        self.assertEqual((me['username'], me['role'], me['profile']['nama_unit']), ('alice', 'donor', 'Unit'))
        self.assertEqual(client.post('/api/auth/logout/').status_code, 403)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        self.assertEqual(client.post('/api/auth/logout/', HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(client.get('/api/auth/me/').status_code, 401)

    def test_registration_and_profile_edits(self):
        client = Client(enforce_csrf_checks=True)
        data = {'role': 'penerima', 'username': 'baru', 'password1': 'longsecret123!', 'password2': 'longsecret123!', 'nama_lengkap': 'Nama', 'nim': '1234567890', 'fakultas': 'fasilkom', 'kontak': 'private'}
        body = json.dumps(data)
        self.assertEqual(client.post('/api/auth/register/', body, content_type='application/json').status_code, 403)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        response = client.post('/api/auth/register/', body, content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['role'], 'penerima')
        me = client.get('/api/auth/me/').json()
        self.assertEqual((me['role'], me['profile']['nama_lengkap']), ('penerima', 'Nama'))
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        patch = lambda obj: client.patch('/api/auth/me/', json.dumps(obj), content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(patch({'nim': '0000000000', 'terverifikasi': True, 'user': 999}).status_code, 400)
        self.assertEqual(patch({'nama_lengkap': 'Nama Baru'}).status_code, 200)
        p = ProfilPenerima.objects.get(user__username='baru')
        self.assertEqual((p.nama_lengkap, p.nim, p.terverifikasi), ('Nama Baru', '1234567890', False))

    def test_donor_registration_validation_and_patch_csrf(self):
        client = Client(enforce_csrf_checks=True)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        data = {'role': 'donor', 'username': 'unit', 'password1': 'longsecret123!', 'password2': 'longsecret123!', 'nama_unit': 'Unit', 'jenis': 'kantin', 'kontak': 'mail'}
        bad = dict(data, jenis='invalid')
        self.assertEqual(client.post('/api/auth/register/', json.dumps(bad), content_type='application/json', HTTP_X_CSRFTOKEN=token).status_code, 400)
        self.assertFalse(User.objects.filter(username='unit').exists())
        response = client.post('/api/auth/register/', json.dumps(data), content_type='application/json', HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()['role'], 'donor')
        body = json.dumps({'nama_unit': 'Changed'})
        self.assertEqual(client.patch('/api/auth/me/', body, content_type='application/json').status_code, 403)
        token = client.get('/api/auth/csrf/').json()['csrfToken']
        self.assertEqual(client.patch('/api/auth/me/', body, content_type='application/json', HTTP_X_CSRFTOKEN=token).status_code, 200)
        self.assertEqual(ProfilDonor.objects.get(user__username='unit').nama_unit, 'Changed')
        self.assertEqual(client.patch('/api/auth/me/', json.dumps({'terverifikasi': True}), content_type='application/json', HTTP_X_CSRFTOKEN=token).status_code, 400)

    def test_profile_privacy(self):
        u = User.objects.create_user('donor', password='testpass')
        ProfilDonor.objects.create(user=u, nama_unit='Unit', jenis='kantin', kontak='secret')
        a = User.objects.create_user('a', password='testpass')
        b = User.objects.create_user('b', password='testpass')
        pa = ProfilPenerima.objects.create(user=a, nama_lengkap='A', nim='1', fakultas='fasilkom', kontak='secret-a')
        pb = ProfilPenerima.objects.create(user=b, nama_lengkap='B', nim='2', fakultas='fasilkom', kontak='secret-b')
        self.client.force_login(a)
        donor = self.client.get('/api/profil-donor/').json()[0]
        self.assertNotIn('kontak', donor)
        self.assertNotIn('user', donor)
        recipients = self.client.get('/api/profil-penerima/').json()
        self.assertEqual([item['id'] for item in recipients], [pa.id])
        self.assertEqual(self.client.get(f'/api/profil-penerima/{pb.id}/').status_code, 404)
