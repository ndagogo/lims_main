"""Idle auto-logout must not trap staff on a CSRF 403 page."""
from django.contrib.auth import get_user_model
from django.test import Client, TestCase

User = get_user_model()


class IdleLogoutTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='idle.user', email='idle.user@example.test',
            password='A-long-unique-password-2026!',
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_get_idle_logout_clears_session_and_redirects(self):
        response = self.client.get('/logout/?reason=idle')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])
        # Session is anonymous after logout.
        follow = self.client.get('/laboratory/')
        self.assertEqual(follow.status_code, 302)
        self.assertIn('/login/', follow['Location'])

    def test_stale_csrf_post_to_logout_recovers_to_login(self):
        enforcing = Client(enforce_csrf_checks=True)
        enforcing.force_login(self.user)
        enforcing.get('/')
        response = enforcing.post(
            '/logout/',
            {'csrfmiddlewaretoken': 'definitely-not-the-real-token'},
        )
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])


class CsrfFailureLogoutRecoveryTests(TestCase):
    def test_csrf_failure_view_on_logout_redirects(self):
        from django.contrib.sessions.middleware import SessionMiddleware
        from django.test import RequestFactory

        from core.views import csrf_failure

        request = RequestFactory().post('/logout/')
        request.user = User.objects.create_user(
            username='csrf.user', email='csrf.user@example.test',
            password='A-long-unique-password-2026!',
        )
        middleware = SessionMiddleware(lambda r: None)
        middleware.process_request(request)
        request.session.save()
        response = csrf_failure(request, reason='CSRF token from POST incorrect.')
        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])
