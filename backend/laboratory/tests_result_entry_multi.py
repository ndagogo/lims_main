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

    def test_comment_result_opens_the_rich_text_editor(self):
        sample = self.samples[0]
        comment = TestParameter.objects.create(
            test=self.tests[0], code='MPNOTE', name='Comment', result_type='COMMENT',
            is_required=True, display_order=2,
        )
        from laboratory.formats import ensure_test_format, map_parameter
        template = ensure_test_format(self.tests[0])
        map_parameter(template, self.params[0], display_order=1)
        map_parameter(template, comment, display_order=2, is_required=True)
        page = self.screen.get(f'/laboratory/?stage=entry&esel={sample.pk}&emulti={sample.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, f'data-comment-target="comment-value-{sample.pk}-{comment.pk}"')
        self.assertContains(page, 'Rich text editor')
        self.assertContains(page, 'data-cmd="superscript"')
        saved = self.screen.post('/laboratory/', {
            'action': 'enter_results',
            'stage': 'entry',
            'sample': str(sample.pk),
            'esel': str(sample.pk),
            'sample_ids': [str(sample.pk)],
            f'param-{sample.pk}-{self.params[0].pk}': '5.2',
            f'param-{sample.pk}-{comment.pk}': '<p>Count &lt; 10<sup>3</sup> &gt; cutoff ^^</p><script>alert(1)</script>',
            f'flag-{sample.pk}-{self.params[0].pk}': 'NORMAL',
            f'show-{sample.pk}-{self.params[0].pk}': '1',
            f'show-{sample.pk}-{comment.pk}': '1',
        })
        self.assertEqual(saved.status_code, 302)
        row = ResultValue.objects.get(result__sample=sample, parameter=comment)
        self.assertIn('<sup>3</sup>', row.value)
        self.assertIn('&lt;', row.value)
        self.assertNotIn('script', row.value.lower())
        again = self.screen.get(f'/laboratory/?stage=entry&esel={sample.pk}&emulti={sample.pk}')
        self.assertContains(again, '<sup>3</sup>')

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

    def test_entry_lists_only_the_latest_patient_until_one_is_chosen(self):
        other = Patient.objects.create(first_name='Older', last_name='Patient', phone_number='08011110000')
        other_visit = Visit.objects.create(patient=other, centre=self.centre, registered_by=self.user)
        older_test = Test.objects.create(
            code='OLD', name='Older Only Test', department='PATHOLOGY', department_code='3',
            service_group=self.samples[0].order.test.service_group, specimen='Serum',
        )
        older_order = LabOrder.objects.create(visit=other_visit, test=older_test, price='1000')
        Sample.objects.create(
            order=older_order, centre=self.centre, status='PROCESSING',
            collected_by=self.user, specimen_type='Serum',
        )
        for sample in self.samples:
            sample.save(update_fields=['updated_at'])
        latest = self.screen.get('/laboratory/?stage=entry')
        self.assertEqual(latest.status_code, 200)
        self.assertContains(latest, 'Pending for Result Entry')
        self.assertContains(latest, 'Open patients ready for result entry')
        self.assertContains(latest, 'Result Rejection')
        self.assertContains(latest, 'FSH')
        self.assertContains(latest, self.visit.visit_id)
        self.assertContains(latest, other_visit.visit_id)
        self.assertNotContains(latest, 'Older Only Test')

        chosen = self.screen.get(f'/laboratory/?stage=entry&evisit={other_visit.pk}')
        self.assertContains(chosen, 'Older Only Test')
        self.assertContains(chosen, 'Tests for')
        self.assertNotContains(chosen, 'FSH')

    def test_result_rejection_returns_tests_to_department_receiving(self):
        from laboratory.models import BatchSample, SampleBatch

        sample = self.samples[0]
        param = self.params[0]
        batch = SampleBatch.objects.create(centre=self.centre, status='RECEIVED', created_by=self.user)
        BatchSample.objects.create(
            batch=batch, sample=sample, receive_disposition='ACCEPTED', added_by=self.user,
        )
        SampleProcessing.objects.create(
            sample=sample, action='PROCESSING_STARTED', notes='Started on department accept',
            performed_by=self.user,
        )
        result = LabResult.objects.create(sample=sample, status='DRAFT', entered_by=self.user, narrative='draft')
        ResultValue.objects.create(result=result, parameter=param, value='8.2', flag='NORMAL')
        sample.status = 'RESULT_ENTERED'
        sample.save(update_fields=['status', 'updated_at'])

        response = self.screen.post('/laboratory/', {
            'action': 'reject_entry',
            'stage': 'entry',
            'evisit': str(self.visit.pk),
            'sample_ids': [str(sample.pk)],
            'reject_reason': 'Wrong sample labelled',
        })
        self.assertEqual(response.status_code, 302)
        sample.refresh_from_db()
        self.assertEqual(sample.status, 'BATCHED')
        self.assertFalse(LabResult.objects.filter(sample=sample).exists())
        self.assertFalse(sample.processing_records.filter(completed_at__isnull=True).exists())
        line = BatchSample.objects.get(batch=batch, sample=sample)
        self.assertEqual(line.receive_disposition, 'PENDING')
        self.assertIn('Wrong sample', line.remarks)

        entry = self.screen.get(f'/laboratory/?stage=entry&evisit={self.visit.pk}')
        self.assertNotContains(entry, sample.sample_id)
        self.assertContains(entry, self.samples[1].sample_id)

        department = self.screen.get(f'/laboratory/?stage=process&batch={batch.pk}')
        self.assertContains(department, f'name="accept" value="{sample.sample_id}"')
