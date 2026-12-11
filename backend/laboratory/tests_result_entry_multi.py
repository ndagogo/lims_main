"""Result entry multi-select and namespaced param notes."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase

from billing.models import Invoice, InvoiceItem, Payment
from core.models import Centre, UserCentreAccess
from patients.models import Patient, Visit
from .models import (
    LabOrder, LabResult, ResultValue, Sample, SampleCodeConfig, SampleProcessing,
    ServiceGroup, Tariff, Test, TestParameter,
)

User = get_user_model()


class ResultEntryMultiSelectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='entry.multi', email='entry.multi@example.test',
            password='Strong-test-password-2026!',
        )
        self.user.groups.add(Group.objects.get_or_create(name='Laboratory Scientist')[0])
        self.centre = Centre.objects.create(code='REM', name='Result Entry Multi')
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
        )
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='7')
        patient = Patient.objects.create(first_name='Multi', last_name='Entry', phone_number='08099998888')
        self.visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.user)
        group = ServiceGroup.objects.create(name='Hormones', code='3')
        tariff = Tariff.objects.create(name='Standard')
        self.tests = []
        self.samples = []
        self.params = []
        for code, name in (('FSH', 'FSH'), ('LH', 'LH'), ('E2', 'Estradiol')):
            test = Test.objects.create(
                code=code, name=name, department='PATHOLOGY', department_code='3',
                service_group=group, specimen='Serum',
            )
            param = TestParameter.objects.create(
                test=test, code=code, name=name, unit='mIU/mL', display_order=1,
            )
            order = LabOrder.objects.create(visit=self.visit, test=test, tariff=tariff, price='4000')
            invoice = Invoice.objects.create(visit=self.visit, created_by=self.user, status='UNPAID')
            InvoiceItem.objects.create(
                invoice=invoice, lab_order=order, test=test, tariff=tariff,
                unit_price=Decimal('4000.00'),
            )
            Payment.objects.create(
                invoice=invoice, amount=Decimal('4000.00'), method='CASH', received_by=self.user,
            )
            sample = Sample.objects.create(
                order=order, centre=self.centre, status='PROCESSING',
                collected_by=self.user, specimen_type='Serum',
            )
            self.tests.append(test)
            self.samples.append(sample)
            self.params.append(param)
        self.screen = Client()
        self.screen.force_login(self.user)

    def test_desk_loads_multiple_selected_panels(self):
        a, b = self.samples[0], self.samples[1]
        page = self.screen.get(
            f'/laboratory/?stage=entry&esel={a.pk}&emulti={a.pk}&emulti={b.pk}'
        )
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'FSH')
        self.assertContains(page, 'LH')
        self.assertContains(page, 'Parameter Note')
        self.assertContains(page, f'param-{a.pk}-{self.params[0].pk}')
        self.assertContains(page, f'param-{b.pk}-{self.params[1].pk}')
        self.assertContains(page, 'data-note-target')

    def test_multi_save_stores_values_and_html_note(self):
        a, b = self.samples[0], self.samples[1]
        pa, pb = self.params[0], self.params[1]
        response = self.screen.post('/laboratory/', {
            'action': 'enter_results',
            'stage': 'entry',
            'sample': str(a.pk),
            'esel': str(a.pk),
            'sample_ids': [str(a.pk), str(b.pk)],
            'emulti': [str(a.pk), str(b.pk)],
            f'param-{a.pk}-{pa.pk}': '5.2',
            f'comment-{a.pk}-{pa.pk}': '<p><b>Follicular</b> phase</p>',
            f'flag-{a.pk}-{pa.pk}': 'NORMAL',
            f'show-{a.pk}-{pa.pk}': '1',
            f'param-{b.pk}-{pb.pk}': '3.1',
            f'comment-{b.pk}-{pb.pk}': '',
            f'flag-{b.pk}-{pb.pk}': 'NORMAL',
            f'show-{b.pk}-{pb.pk}': '1',
            'narrative': 'Batch hormone entry',
        })
        self.assertEqual(response.status_code, 302)
        ra = LabResult.objects.get(sample=a)
        rb = LabResult.objects.get(sample=b)
        self.assertEqual(ra.status, 'DRAFT')
        self.assertEqual(rb.status, 'DRAFT')
        va = ResultValue.objects.get(result=ra, parameter=pa)
        vb = ResultValue.objects.get(result=rb, parameter=pb)
        self.assertEqual(va.value, '5.2')
        self.assertIn('<b>Follicular</b>', va.comment)
        self.assertEqual(vb.value, '3.1')

    def test_department_accept_processing_row_does_not_block_result_entry(self):
        sample = self.samples[0]
        param = self.params[0]
        SampleProcessing.objects.create(
            sample=sample, action='PROCESSING_STARTED', notes='Started on department accept',
            performed_by=self.user,
        )
        response = self.screen.post('/laboratory/', {
            'action': 'enter_results',
            'stage': 'entry',
            'sample': str(sample.pk),
            'sample_ids': [str(sample.pk)],
            f'param-{sample.pk}-{param.pk}': '4.8',
            f'flag-{sample.pk}-{param.pk}': 'NORMAL',
            f'show-{sample.pk}-{param.pk}': '1',
        })
        self.assertEqual(response.status_code, 302)
        result = LabResult.objects.get(sample=sample)
        self.assertEqual(result.status, 'DRAFT')
        self.assertEqual(ResultValue.objects.get(result=result, parameter=param).value, '4.8')
        self.assertTrue(sample.processing_records.filter(completed_at__isnull=True).exists())
