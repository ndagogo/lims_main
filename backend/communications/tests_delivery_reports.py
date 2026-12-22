from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.utils import timezone

from communications.crypto import encrypt_secret
from communications.delivery_reports import refresh_sms_delivery
from communications.models import MessagingGateway, NotificationOutbox
from core.models import Centre


class ActualStatusTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='Nowas')

    def _note(self, **kwargs):
        defaults = dict(
            centre=self.centre, channel='SMS', recipient='2348012345678',
            body='Hello from the lab', status='SENT', provider_message_id='msg_abc',
            sent_at=timezone.now(),
        )
        defaults.update(kwargs)
        return NotificationOutbox.objects.create(**defaults)

    def test_an_accepted_sms_is_not_called_delivered(self):
        note = self._note()
        self.assertEqual(note.actual_status, 'Submitted')
        note.delivery_status = 'SENT'
        self.assertEqual(note.actual_status, 'SENT')
        note.delivery_status = 'DELIVERED'
        self.assertEqual(note.actual_status, 'DELIVERED')

    def test_email_acceptance_stays_accepted(self):
        note = self._note(channel='EMAIL', recipient='ada@example.test', provider_message_id='email:1')
        self.assertEqual(note.actual_status, 'Accepted')

    def test_report_row_is_stored_from_the_provider_payload(self):
        MessagingGateway.objects.create(
            channel='SMS', provider='multitexter', is_enabled=True, auth_mode='api_key',
            api_key_cipher=encrypt_secret('org-key'), sender_name='AUXASOFT',
        )
        note = self._note()
        payload = {
            'status': 1,
            'data': [{
                'status': 'DELIVERED',
                'content': 'Hello from the lab',
                'recipient': '08012345678',
                'sender_name': 'auxanosoft',
                'remotemsgid': 'remote-1',
                'disptachtime': '2026-12-20 10:29:48',
                'messageid': 99,
            }],
        }
        with patch('communications.delivery_reports._post_json', return_value=payload):
            error = refresh_sms_delivery([note])
        self.assertEqual(error, '')
        note.refresh_from_db()
        self.assertEqual(note.delivery_status, 'DELIVERED')
        self.assertEqual(note.provider_reference, 'remote-1')
        self.assertEqual(note.sender_name, 'auxanosoft')

    def test_dashboard_lists_each_channel_without_inventing_delivery(self):
        self._note()
        self._note(channel='EMAIL', recipient='ada@example.test', provider_message_id='email:1', body='Mail body')
        self._note(channel='WHATSAPP', provider_message_id='', body='Chat body', status='QUEUED')
        user = get_user_model().objects.create_user('admin', password='pass', is_superuser=True)
        client = Client()
        client.force_login(user)
        sms = client.get('/platform/delivery-reports/', {'channel': 'SMS'})
        self.assertEqual(sms.status_code, 200)
        self.assertContains(sms, 'Submitted')
        self.assertContains(sms, 'View details')
        self.assertNotContains(sms, 'Delivered')
        note = NotificationOutbox.objects.filter(channel='SMS').first()
        detail = client.get('/platform/delivery-reports/', {'channel': 'SMS', 'message': note.pk})
        self.assertContains(detail, 'Full message')
        self.assertContains(detail, note.body)
        email = client.get('/platform/delivery-reports/', {'channel': 'EMAIL'})
        self.assertContains(email, 'Accepted')
        self.assertNotContains(email, 'Delivered')
        whatsapp = client.get('/platform/delivery-reports/', {'channel': 'WHATSAPP'})
        self.assertContains(whatsapp, 'Queued')
        self.assertNotContains(whatsapp, 'Hello from the lab')
