"""First Review desk: workbench, hold/skip, and approve path."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase

from billing.models import Invoice, InvoiceItem, Payment
from core.models import Centre, UserCentreAccess
from patients.models import Patient, Visit
from .models import (
    LabOrder, LabResult, ResultReview, ResultValue, Sample, SampleCodeConfig,
    ServiceGroup, Tariff, Test, TestParameter,
)

User = get_user_model()


class FirstReviewDeskTests(TestCase):
    def setUp(self):
        self.author = User.objects.create_user(
            username='entry_tech', email='entry@example.test', password='Strong-test-password-2026!',
        )
        self.reviewer = User.objects.create_user(
            username='reviewer1', email='review@example.test', password='Strong-test-password-2026!',
        )
        for user, roles in (
            (self.author, ['Laboratory Scientist']),
            (self.reviewer, ['Laboratory Scientist', 'Lab Manager']),
        ):
            for role in roles:
                user.groups.add(Group.objects.get_or_create(name=role)[0])
        self.centre = Centre.objects.create(code='FRC', name='First Review Centre')
        for user in (self.author, self.reviewer):
            UserCentreAccess.objects.create(
                user=user, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
            )
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='9')
        patient = Patient.objects.create(first_name='Review', last_name='Patient', phone_number='08011112222')
        self.visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.author)
        group = ServiceGroup.objects.create(name='Chemistry', code='2')
        self.test = Test.objects.create(
            code='UA', name='Uric Acid', department='PATHOLOGY',
            department_code='2', service_group=group, specimen='Serum',
        )
        self.param = TestParameter.objects.create(
            test=self.test, code='URIC', name='Uric Acid', unit='mmol/L', display_order=1,
        )
        tariff = Tariff.objects.create(name='Standard')
        self.order = LabOrder.objects.create(visit=self.visit, test=self.test, tariff=tariff, price='3000')
        invoice = Invoice.objects.create(visit=self.visit, created_by=self.author, status='UNPAID')
        InvoiceItem.objects.create(
            invoice=invoice, lab_order=self.order, test=self.test, tariff=tariff,
            unit_price=Decimal('3000.00'),
        )
        Payment.objects.create(
            invoice=invoice, amount=Decimal('3000.00'), method='CASH', received_by=self.author,
        )
        self.sample = Sample.objects.create(
            order=self.order, centre=self.centre, status='UNDER_REVIEW',
            collected_by=self.author, specimen_type='Serum',
        )
        self.result = LabResult.objects.create(
            sample=self.sample, status='SUBMITTED', entered_by=self.author, narrative='Within trend',
        )
        ResultValue.objects.create(
            result=self.result, parameter=self.param, value='0.45', flag='NORMAL',
            reference_display='0.18 - 0.48 mmol/L',
        )
        self.screen = Client()
        self.screen.force_login(self.reviewer)

    def test_first_review_desk_renders_workbench(self):
        page = self.screen.get('/laboratory/?stage=review')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'First Review')
        self.assertContains(page, self.sample.sample_id)
        self.assertContains(page, 'Uric Acid')
        self.assertContains(page, '0.45')
        self.assertContains(page, 'Pending Holds')
        self.assertContains(page, 'On Hold')
        self.assertContains(page, 'Skip')

    def test_hold_skip_and_approve_flow(self):
        held = self.screen.post('/laboratory/', {
            'action': 'hold_review',
            'stage': 'review',
            'result': str(self.result.pk),
            'note': 'Waiting for repeat',
        })
        self.assertEqual(held.status_code, 302)
        self.result.refresh_from_db()
        self.assertTrue(self.result.on_hold)
        self.assertEqual(self.result.hold_note, 'Waiting for repeat')
        self.assertTrue(ResultReview.objects.filter(result=self.result, action='HELD').exists())

        cleared = self.screen.post('/laboratory/', {
            'action': 'clear_hold',
            'stage': 'review',
            'result': str(self.result.pk),
        })
        self.assertEqual(cleared.status_code, 302)
        self.result.refresh_from_db()
        self.assertFalse(self.result.on_hold)

        skipped = self.screen.post('/laboratory/', {
            'action': 'skip_review',
            'stage': 'review',
            'result': str(self.result.pk),
        })
        self.assertEqual(skipped.status_code, 302)
        self.result.refresh_from_db()
        self.assertTrue(self.result.review_skipped)

        restored = self.screen.post('/laboratory/', {
            'action': 'unskip_review',
            'stage': 'review',
            'result': str(self.result.pk),
        })
        self.assertEqual(restored.status_code, 302)
        self.result.refresh_from_db()
        self.assertFalse(self.result.review_skipped)

        approved = self.screen.post('/laboratory/', {
            'action': 'first_review',
            'stage': 'review',
            'result': str(self.result.pk),
            'note': 'Looks good',
        })
        self.assertEqual(approved.status_code, 302)
        self.result.refresh_from_db()
        self.assertEqual(self.result.status, 'REVIEWED')
        self.assertEqual(self.result.reviewed_by_id, self.reviewer.pk)
