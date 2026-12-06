from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client, TestCase

from communications.messaging import template_key
from communications.models import NotificationTemplate
from core.models import Centre
from core.platform_admin import _normalize_template_key


class NotificationTemplateSeedTests(TestCase):
    def test_seed_creates_missing_keys_without_overwriting_custom_copy(self):
        key = template_key('registration-success', 'SMS')
        NotificationTemplate.objects.create(
            key=key,
            name='Custom registration SMS',
            channel='SMS',
            body_template='Custom body for {{ patient_name }}',
            is_active=True,
        )
        call_command('seed_notification_templates')
        row = NotificationTemplate.objects.get(key=key)
        self.assertEqual(row.body_template, 'Custom body for {{ patient_name }}')
        self.assertEqual(row.name, 'Custom registration SMS')
        self.assertGreaterEqual(NotificationTemplate.objects.count(), 33)

    def test_seed_force_overwrites_existing_copy(self):
        key = template_key('registration-success', 'SMS')
        NotificationTemplate.objects.create(
            key=key,
            name='Custom registration SMS',
            channel='SMS',
            body_template='Custom body for {{ patient_name }}',
            is_active=True,
        )
        call_command('seed_notification_templates', force=True)
        row = NotificationTemplate.objects.get(key=key)
        self.assertNotEqual(row.body_template, 'Custom body for {{ patient_name }}')
        self.assertIn('{{ patient_name }}', row.body_template)
        self.assertIn('Registration success', row.name)


class NotificationTemplateNormalizeTests(TestCase):
    def test_normalize_appends_channel_suffix(self):
        self.assertEqual(
            _normalize_template_key('registration-success', 'SMS'),
            'registration-success-sms',
        )
        self.assertEqual(
            _normalize_template_key('registration-success-email', 'SMS'),
            'registration-success-sms',
        )


class NotificationTemplateScreenTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        User = get_user_model()
        self.user = User.objects.create_user(username='admin', password='pass', is_staff=True, is_superuser=True)
        self.client = Client()
        self.client.force_login(self.user)
        call_command('seed_notification_templates')

    def test_list_supports_search_and_channel_filter(self):
        page = self.client.get('/platform/notification-templates/', {'q': 'result-ready', 'channel': 'SMS', 'per': 25})
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'result-ready-sms')
        self.assertNotContains(page, 'result-ready-email')
        self.assertContains(page, 'Must end with')

    def test_create_normalizes_key_and_rejects_duplicate_with_search_redirect(self):
        created = self.client.post('/platform/notification-templates/', {
            'action': 'create',
            'key': 'registration-success',
            'name': 'Dup attempt',
            'channel': 'SMS',
            'subject_template': '',
            'body_template': 'Hello {{ patient_name }}',
        })
        self.assertEqual(created.status_code, 302)
        self.assertIn('q=registration-success-sms', created['Location'])
        self.assertIn('channel=SMS', created['Location'])
