import json
import os
import subprocess
import sys

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings


@override_settings(CORS_ALLOWED_ORIGINS=['http://localhost:8080'], CSRF_TRUSTED_ORIGINS=['http://localhost:8080'])
class FlutterWebSessionTests(TestCase):
    origin = 'http://localhost:8080'

    def test_preflight_allows_only_configured_origin_with_credentials(self):
        client = Client()
        for origin, allowed in [(self.origin, True), ('http://localhost:8081', False),
                                ('https://evil.example', False)]:
            with self.subTest(origin=origin):
                response = client.options('/api/auth/login/', HTTP_ORIGIN=origin,
                                          HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
                                          HTTP_ACCESS_CONTROL_REQUEST_HEADERS='content-type,x-csrftoken')
                self.assertEqual(response.get('access-control-allow-origin'), origin if allowed else None)
                self.assertEqual(response.get('access-control-allow-credentials'), 'true' if allowed else None)

    def test_cross_origin_login_requires_valid_csrf_and_trusted_origin(self):
        get_user_model().objects.create_user(username='alice', password='test-pass-123')
        client = Client(enforce_csrf_checks=True)
        token_response = client.get('/api/auth/csrf/', HTTP_ORIGIN=self.origin)
        self.assertEqual(token_response.get('access-control-allow-credentials'), 'true')
        token = token_response.json()['csrfToken']
        payload = json.dumps({'username': 'alice', 'password': 'test-pass-123'})
        def login(origin, csrf=None):
            headers = {'HTTP_ORIGIN': origin}
            if csrf:
                headers['HTTP_X_CSRFTOKEN'] = csrf
            return client.post('/api/auth/login/', payload, content_type='application/json', **headers)
        self.assertEqual(login(self.origin).status_code, 403)
        self.assertEqual(login('http://localhost:8081', token).status_code, 403)
        response = login(self.origin, token)
        self.assertEqual(response.status_code, 200)
        self.assertIn('sessionid', response.cookies)
        self.assertEqual(client.get('/api/auth/me/', HTTP_ORIGIN=self.origin).status_code, 200)

    def test_claim_session_mutation_requires_csrf(self):
        user = get_user_model().objects.create_user(username='claimuser', password='test-pass-123')
        client = Client(enforce_csrf_checks=True)
        client.force_login(user)
        response = client.post('/klaim/api/claim/', {}, HTTP_ORIGIN=self.origin)
        self.assertEqual(response.status_code, 403)
        self.assertIn('CSRF', str(response.content))
        token = client.get('/api/auth/csrf/', HTTP_ORIGIN=self.origin).json()['csrfToken']
        response = client.post('/klaim/api/claim/', {}, HTTP_ORIGIN=self.origin, HTTP_X_CSRFTOKEN=token)
        self.assertNotIn('CSRF', str(response.content))
        self.assertEqual(response.status_code, 403)  # No recipient profile, but CSRF passed.

    @override_settings(SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SESSION_COOKIE_SAMESITE='None', CSRF_COOKIE_SAMESITE='None')
    def test_secure_registration_and_login_cookies(self):
        client = Client(enforce_csrf_checks=True)
        origin = self.origin
        token_response = client.get('/api/auth/csrf/', secure=True, HTTP_ORIGIN=origin)
        csrf_cookie = token_response.cookies['csrftoken']
        self.assertTrue(csrf_cookie['secure'])
        self.assertEqual(csrf_cookie['samesite'], 'None')
        token = token_response.json()['csrfToken']
        payload = {'role': 'penerima', 'username': 'newuser', 'email': 'new@example.com', 'password1': 'sandi-kuat-789', 'password2': 'sandi-kuat-789', 'nama_lengkap': 'Fikri', 'nim': '2506621655', 'fakultas': 'fasilkom', 'kontak': 'fikri@ui.ac.id'}
        missing = client.post('/api/auth/register/', json.dumps(payload), content_type='application/json', secure=True, HTTP_ORIGIN=origin)
        self.assertEqual(missing.status_code, 403)
        response = client.post('/api/auth/register/', json.dumps(payload), content_type='application/json', secure=True, HTTP_ORIGIN=origin, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(response.cookies['sessionid']['secure'])
        self.assertEqual(response.cookies['sessionid']['samesite'], 'None')
        client = Client(enforce_csrf_checks=True)
        token = client.get('/api/auth/csrf/', secure=True, HTTP_ORIGIN=origin).json()['csrfToken']
        login = client.post('/api/auth/login/', json.dumps({'username': 'newuser', 'password': 'sandi-kuat-789'}), content_type='application/json', secure=True, HTTP_ORIGIN=origin, HTTP_X_CSRFTOKEN=token)
        self.assertEqual(login.status_code, 200)
        self.assertTrue(login.cookies['sessionid']['secure'])
        self.assertEqual(login.cookies['sessionid']['samesite'], 'None')
        self.assertEqual(client.get('/api/auth/me/', secure=True, HTTP_ORIGIN=origin).json()['username'], 'newuser')

    def test_production_cookie_attributes_and_local_http_defaults(self):
        script = ("import json, os; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pts_project.settings'); from django.conf import settings as s; "
                  "print(json.dumps([s.SESSION_COOKIE_SECURE, s.SESSION_COOKIE_SAMESITE, "
                  "s.CSRF_COOKIE_SECURE, s.CSRF_COOKIE_SAMESITE]))")
        for production, expected in [('True', [True, 'None', True, 'None']),
                                     ('False', [False, 'Lax', False, 'Lax'])]:
            env = dict(os.environ, PRODUCTION=production)
            output = subprocess.check_output([sys.executable, '-c', script], env=env, text=True)
            self.assertEqual(json.loads(output), expected)


class OriginConfigurationTests(TestCase):
    def test_origins_are_opt_in_even_in_production(self):
        script = "import json; from django.conf import settings as s; print(json.dumps([s.CORS_ALLOWED_ORIGINS, s.CSRF_TRUSTED_ORIGINS]))"
        for origins in ('', 'http://localhost:8080,http://127.0.0.1:8080'):
            env = dict(os.environ, DJANGO_SETTINGS_MODULE='pts_project.settings', PRODUCTION='True', FLUTTER_WEB_ORIGINS=origins)
            cors, csrf = json.loads(subprocess.check_output([sys.executable, '-c', script], env=env, text=True))
            expected = origins.split(',') if origins else []
            self.assertEqual(cors, expected)
            for origin in ('http://localhost:8080', 'http://127.0.0.1:8080'):
                self.assertEqual(origin in csrf, origin in expected)
