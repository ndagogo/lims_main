"""Authentication desk: workbench, hold/skip, preview, and authenticate path."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase

from billing.models import Invoice, InvoiceItem, Payment
from core.models import Centre, UserCentreAccess
from patients.models import Patient, Visit
from .models import (
    LabOrder, LabResult, ResultReview, ResultValue, Sample, SampleCodeConfig,
    ServiceGroup, Tariff, Test, TestParameter,
)

User = get_user_model()


class AuthenticationDeskTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(
            username='auth_entry', email='auth_entry@example.test', password='Strong-test-password-2026!',
        )
        self.reviewer = User.objects.create_user(
            username='auth_reviewer', email='auth_review@example.test', password='Strong-test-password-2026!',
        )
        self.authenticator = User.objects.create_user(
            username='auth_manager', email='auth_mgr@example.test', password='Strong-test-password-2026!',
        )
        for user, roles in (
            (self.author, ['Laboratory Scientist']),
            (self.reviewer, ['Laboratory Scientist']),
            (self.authenticator, ['Laboratory Scientist', 'Lab Manager']),
        ):
            for role in roles:
                user.groups.add(Group.objects.get_or_create(name=role)[0])
        self.centre = Centre.objects.create(code='AUC', name='Authentication Centre')
        for user in (self.author, self.reviewer, self.authenticator):
            UserCentreAccess.objects.create(
                user=user, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
            )
        # Minimal PNG signature for authenticator.
        png = (
            b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS'
            b'\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
        )
        self.authenticator.signature = SimpleUploadedFile('sig.png', png, content_type='image/png')
        self.authenticator.save(update_fields=['signature'])

        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='8')
        patient = Patient.objects.create(first_name='Auth', last_name='Patient', phone_number='08033334444')
        self.visit = Visit.objects.create(
            patient=patient, centre=self.centre, registered_by=self.author,
            ward_name='Male Medical', care_setting='IP', bed_number='12', room_number='B2',
        )
        group = ServiceGroup.objects.create(name='Immunology', code='4')
        self.test = Test.objects.create(
            code='IGE', name='Immunoglobulin E', department='PATHOLOGY',
            department_code='4', service_group=group, specimen='Serum',
        )
        self.param = TestParameter.objects.create(
            test=self.test, code='IGE', name='IgE', unit='IU/mL', display_order=1,
        )
        tariff = Tariff.objects.create(name='Standard')
        self.order = LabOrder.objects.create(visit=self.visit, test=self.test, tariff=tariff, price='5000')
        invoice = Invoice.objects.create(visit=self.visit, created_by=self.author, status='UNPAID')
        InvoiceItem.objects.create(
            invoice=invoice, lab_order=self.order, test=self.test, tariff=tariff,
            unit_price=Decimal('5000.00'),
        )
        Payment.objects.create(
            invoice=invoice, amount=Decimal('5000.00'), method='CASH', received_by=self.author,
        )
        self.sample = Sample.objects.create(
            order=self.order, centre=self.centre, status='UNDER_REVIEW',
            collected_by=self.author, specimen_type='Serum',
        )
        self.result = LabResult.objects.create(
            sample=self.sample, status='REVIEWED', entered_by=self.author,
            reviewed_by=self.reviewer, narrative='Ready for auth',
        )
        ResultValue.objects.create(
            result=self.result, parameter=self.param, value='42', flag='NORMAL',
            reference_display='< or = 100 IU/mL',
        )
        self.screen = Client()
        self.screen.force_login(self.authenticator)

    def test_authentication_desk_renders_workbench(self):
        page = self.screen.get('/laboratory/?stage=auth')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Authentication')
        self.assertContains(page, self.sample.sample_id)
        self.assertContains(page, 'Immunoglobulin E')
        self.assertContains(page, 'Pending Holds')
        self.assertContains(page, 'On Hold')
        self.assertContains(page, 'Skip')
        self.assertContains(page, 'Authenticate')
        self.assertContains(page, 'Male Medical')
        self.assertContains(page, 'Shared report')

    def test_hold_skip_and_authenticate_flow(self):
        held = self.screen.post('/laboratory/', {
            'action': 'hold_authentication',
            'stage': 'auth',
            'result': str(self.result.pk),
            'note': 'Awaiting clinician call',
        })
        self.assertEqual(held.status_code, 302)
        self.result.refresh_from_db()
        self.assertTrue(self.result.auth_on_hold)
        self.assertEqual(self.result.auth_hold_note, 'Awaiting clinician call')
        self.assertTrue(ResultReview.objects.filter(result=self.result, action='AUTH_HELD').exists())

        blocked = self.screen.post('/laboratory/', {
            'action': 'authenticate',
            'stage': 'auth',
            'result': str(self.result.pk),
        })
        self.assertEqual(blocked.status_code, 302)
        self.result.refresh_from_db()
        self.assertEqual(self.result.status, 'REVIEWED')

        cleared = self.screen.post('/laboratory/', {
            'action': 'clear_authentication_hold',
            'stage': 'auth',
            'result': str(self.result.pk),
        })
        self.assertEqual(cleared.status_code, 302)
        self.result.refresh_from_db()
        self.assertFalse(self.result.auth_on_hold)

        skipped = self.screen.post('/laboratory/', {
            'action': 'skip_authentication',
            'stage': 'auth',
            'result': str(self.result.pk),
        })
        self.assertEqual(skipped.status_code, 302)
        self.result.refresh_from_db()
        self.assertTrue(self.result.auth_skipped)

        restored = self.screen.post('/laboratory/', {
            'action': 'unskip_authentication',
            'stage': 'auth',
            'result': str(self.result.pk),
        })
        self.assertEqual(restored.status_code, 302)
        self.result.refresh_from_db()
        self.assertFalse(self.result.auth_skipped)

        notes = self.screen.post('/laboratory/', {
            'action': 'save_authentication_notes',
            'stage': 'auth',
            'result': str(self.result.pk),
            'narrative': 'Final narrative',
            'remarks': 'Share with HQ',
            'shared_report': '1',
        })
        self.assertEqual(notes.status_code, 302)
        self.result.refresh_from_db()
        self.assertEqual(self.result.narrative, 'Final narrative')
        self.assertTrue(self.result.shared_report)

        done = self.screen.post('/laboratory/', {
            'action': 'authenticate',
            'stage': 'auth',
            'result': str(self.result.pk),
            'note': 'Authenticated',
            'shared_report': '1',
        })
        self.assertEqual(done.status_code, 302)
        self.result.refresh_from_db()
        self.assertEqual(self.result.status, 'AUTHENTICATED')
        self.assertEqual(self.result.authenticated_by_id, self.authenticator.pk)
        self.assertTrue(ResultReview.objects.filter(result=self.result, action='AUTHENTICATED').exists())

    def test_preview_pdf_for_reviewed_result(self):
        response = self.screen.get(f'/api/lab-results/{self.result.pk}/pdf/?preview=1')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Content-Type'], 'application/pdf')
        self.assertTrue(response.content.startswith(b'%PDF'))
        self.result.refresh_from_db()
        self.assertEqual(self.result.status, 'REVIEWED')
        self.assertFalse(self.result.configuration_snapshot)
