from datetime import date
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.test import TestCase

from communications.messaging import (
    EVENT_RESULT_READY, notify_patient, notify_payment_receipt, validate_template_text,
)
from communications.models import NotificationOutbox
from core.models import Centre
from patients.models import Patient, Visit
from billing.models import Invoice, Payment


class TemplateVariableTests(TestCase):
    def test_recommended_variables_are_accepted(self):
        validate_template_text('Hello {{ patient_name }} at {{ centre_name }}. Visit {{ visit_id }}. {{ result_link }}')

    def test_unknown_and_sensitive_variables_are_rejected(self):
        with self.assertRaises(ValidationError):
            validate_template_text('See {{ unknown_field }}')
        with self.assertRaises(ValidationError):
            validate_template_text('Your password is {{ password }}')
        with self.assertRaises(ValidationError):
            validate_template_text('Result {{ narrative }}')


class NotificationDeliveryTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        self.patient = Patient.objects.create(
            first_name='Ada', last_name='Okeke', phone_number='8012345678',
            email='ada@example.test', date_of_birth=date(1990, 1, 2),
            notify_sms=True, notify_email=True, notify_whatsapp=True,
        )
        self.visit = Visit.objects.create(patient=self.patient, centre=self.centre)

    def test_result_ready_uses_each_consented_channel_and_omits_the_result(self):
        notes = notify_patient(
            event_key=EVENT_RESULT_READY, visit=self.visit,
            idempotency_key='result-ready:test',
            extra={'narrative': 'Haemoglobin 12.4'},
        )
        self.assertEqual({note.channel for note in notes}, {'SMS', 'EMAIL', 'WHATSAPP'})
        for note in notes:
            self.assertIn('/portals/patient/access/', note.body)
            self.assertNotIn('Haemoglobin', note.body)
            self.assertNotIn('password', note.body.lower())
        self.patient.notify_email = False
        self.patient.notify_whatsapp = False
        self.patient.save(update_fields=['notify_email', 'notify_whatsapp'])
        again = notify_patient(event_key=EVENT_RESULT_READY, visit=self.visit, idempotency_key='result-ready:sms-only')
        self.assertEqual([note.channel for note in again], ['SMS'])

    def test_result_link_uses_the_hours_the_admin_saved(self):
        from django.utils import timezone
        from core.organization import clear_organization_cache, save_organization_profile
        from portals.models import PortalAccessToken
        save_organization_profile(result_link_hours=48)
        clear_organization_cache()
        notify_patient(event_key=EVENT_RESULT_READY, visit=self.visit, idempotency_key='result-ready:hours')
        token = PortalAccessToken.objects.order_by('-created_at').first()
        remaining = token.expires_at - timezone.now()
        self.assertGreater(remaining.total_seconds(), 47 * 3600)
        self.assertLess(remaining.total_seconds(), 49 * 3600)

    def test_inactive_payment_receipt_sms_is_not_sent(self):
        from communications.messaging import EVENT_PAYMENT_RECEIPT, template_key
        from communications.models import NotificationTemplate
        NotificationTemplate.objects.create(
            key=template_key(EVENT_PAYMENT_RECEIPT, 'SMS'),
            name='Payment receipt SMS',
            channel='SMS',
            body_template='Hi {{ patient_name }}, receipt {{ receipt_number }}',
            is_active=False,
        )
        NotificationTemplate.objects.create(
            key=template_key(EVENT_PAYMENT_RECEIPT, 'EMAIL'),
            name='Payment receipt email',
            channel='EMAIL',
            subject_template='Receipt {{ receipt_number }}',
            body_template='Email receipt {{ receipt_number }}',
            is_active=True,
        )
        NotificationTemplate.objects.create(
            key=template_key(EVENT_PAYMENT_RECEIPT, 'WHATSAPP'),
            name='Payment receipt WhatsApp',
            channel='WHATSAPP',
            body_template='WhatsApp receipt {{ receipt_number }}',
            is_active=False,
        )
        invoice = Invoice.objects.create(visit=self.visit, payer_name='Ada Okeke')
        payment = Payment.objects.create(invoice=invoice, amount=Decimal('1500.00'), method='CASH')
        notify_payment_receipt(payment)
        self.assertFalse(NotificationOutbox.objects.filter(visit=self.visit, channel='SMS').exists())
        self.assertFalse(NotificationOutbox.objects.filter(visit=self.visit, channel='WHATSAPP').exists())
        self.assertTrue(
            NotificationOutbox.objects.filter(
                visit=self.visit, channel='EMAIL', body__icontains=payment.receipt_number,
            ).exists()
        )

    def test_study_assignment_follows_the_radiologist_channel_prefs(self):
        from django.contrib.auth import get_user_model
        from django.utils import timezone
        from communications.inbox import record_study_assigned, record_study_ready
        from radiology.models import ImagingModality, ImagingOrder, RadiologyExam
        User = get_user_model()
        radiologist = User.objects.create_user(
            username='rad-routes', email='rad.routes@example.test', password='A-long-unique-password-2026!',
            first_name='Ife', last_name='Ade', phone_mobile='08030002222',
            notify_sms=True, notify_email=True, notify_whatsapp=True,
        )
        User.objects.create_user(
            username='rad-other', email='rad.other@example.test', password='A-long-unique-password-2026!',
            phone_mobile='08030003333', notify_sms=True, notify_email=True, notify_whatsapp=True,
        )
        modality = ImagingModality.objects.create(centre=self.centre, code='CT1', name='CT Room', modality_type='CT')
        order = ImagingOrder.objects.create(visit=self.visit, modality=modality)
        exam = RadiologyExam.objects.create(order=order, status='ACQUIRED')
        record_study_assigned(exam, radiologist)
        self.assertFalse(NotificationOutbox.objects.filter(recipient__icontains='8030002222').exists())
        exam.pacs_uploaded_at = timezone.now()
        exam.save(update_fields=['pacs_uploaded_at'])
        record_study_assigned(exam, radiologist)
        record_study_assigned(exam, radiologist)
        notes = NotificationOutbox.objects.filter(visit=self.visit)
        self.assertEqual({note.channel for note in notes}, {'SMS', 'EMAIL', 'WHATSAPP'})
        self.assertEqual(notes.count(), 3)
        sms = notes.get(channel='SMS')
        self.assertEqual(sms.recipient, '+2348030002222')
        self.assertIn('Ada Okeke', sms.body)
        self.assertIn('CT Room', sms.body)
        self.assertNotIn('clinical', sms.body.lower())
        self.assertFalse(NotificationOutbox.objects.filter(recipient='rad.other@example.test').exists())
        radiologist.notify_sms = False
        radiologist.notify_whatsapp = False
        radiologist.notify_email = True
        radiologist.save(update_fields=['notify_sms', 'notify_whatsapp', 'notify_email'])
        exam.assigned_radiologist = radiologist
        exam.save(update_fields=['assigned_radiologist'])
        record_study_ready(exam)
        ready = NotificationOutbox.objects.filter(visit=self.visit, idempotency_key__contains=':ready:')
        self.assertEqual([note.channel for note in ready], ['EMAIL'])
        self.assertEqual(ready.get().recipient, 'rad.routes@example.test')
        self.assertFalse(NotificationOutbox.objects.filter(recipient__icontains='8030003333').exists())

    def test_payment_receipt_goes_to_the_patient(self):
        invoice = Invoice.objects.create(visit=self.visit, payer_name='Ada Okeke')
        payment = Payment.objects.create(invoice=invoice, amount=Decimal('1500.00'), method='CASH')
        notify_payment_receipt(payment)
        self.assertTrue(NotificationOutbox.objects.filter(visit=self.visit, channel='SMS', body__icontains=payment.receipt_number).exists())
