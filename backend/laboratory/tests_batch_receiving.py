from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from rest_framework.test import APIClient

from core.models import Centre, UserCentreAccess
from laboratory.models import BatchSample, LabOrder, Sample, SampleBatch, SampleCodeConfig, ServiceGroup, Test
from patients.models import Patient, Visit

User = get_user_model()


class SameCentreDepartmentReceivingTests(TestCase):
    """Same-centre tubes skip Batch Receiving and use Department Receiving."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='recv.staff', email='recv@example.test', password='Strong-test-password-2026!',
        )
        self.user.groups.add(Group.objects.get_or_create(name='Laboratory Scientist')[0])
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        UserCentreAccess.objects.create(user=self.user, centre=self.centre, can_view=True, can_edit=True)
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='2')
        patient = Patient.objects.create(
            first_name='Lisa', last_name='Aneke', phone_number='08033334444', sex='Female',
        )
        visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.user)
        group = ServiceGroup.objects.create(name='Immunology', code='3')
        self.test = Test.objects.create(
            code='AFG', name='Aspergillus IgG', department='IMMUNOLOGY', department_code='3',
            service_group=group, specimen='Serum', container='Yellow Gel Tube',
        )
        order_a = LabOrder.objects.create(visit=visit, test=self.test, price='8000')
        order_b = LabOrder.objects.create(visit=visit, test=self.test, price='8000')
        self.sample_a = Sample.objects.create(order=order_a, centre=self.centre, status='COLLECTED', specimen_type='Serum')
        self.sample_b = Sample.objects.create(order=order_b, centre=self.centre, status='COLLECTED', specimen_type='Serum')
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        created = self.api.post(
            '/api/sample-batches/',
            {
                'centre': str(self.centre.pk),
                'department': 'IMMUNOLOGY',
                'sample_ids': [self.sample_a.sample_id, self.sample_b.sample_id],
            },
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.batch_id = created.data['id']
        sent = self.api.post(f'/api/sample-batches/{self.batch_id}/dispatch/', {}, format='json')
        self.assertEqual(sent.status_code, 200)
        self.screen = Client()
        self.screen.force_login(self.user)

    def test_same_centre_batch_not_on_batch_receiving(self):
        page = self.screen.get(f'/laboratory/?stage=receive&batch={self.batch_id}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Batch Receiving')
        self.assertContains(page, 'Inbound only')
        # Same-centre tubes must not be actionable on Batch Receiving.
        self.assertNotContains(page, f'name="accept" value="{self.sample_a.sample_id}"')
        self.assertContains(page, 'No dispatched batches waiting')

    def test_department_receiving_renders_and_saves_accept_with_temperature(self):
        page = self.screen.get(f'/laboratory/?stage=process&batch={self.batch_id}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Department Receiving')
        self.assertContains(page, self.sample_a.sample_id)
        self.assertContains(page, 'Yellow Gel Tube')
        self.assertContains(page, 'Pending Vacutainer')

        save = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'accept': [self.sample_a.sample_id, self.sample_b.sample_id],
            'receive_temperature': '4.5',
            'receive_comments': 'Cool box intact',
            'remarks-' + self.sample_a.sample_id: 'OK',
        })
        self.assertEqual(save.status_code, 302)
        batch = SampleBatch.objects.get(pk=self.batch_id)
        self.assertEqual(batch.status, 'RECEIVED')
        self.assertEqual(batch.receive_temperature, Decimal('4.5'))
        self.assertEqual(batch.receive_comments, 'Cool box intact')
        self.sample_a.refresh_from_db()
        self.assertEqual(self.sample_a.status, 'PROCESSING')
        line = BatchSample.objects.get(batch=batch, sample=self.sample_a)
        self.assertEqual(line.receive_disposition, 'ACCEPTED')

    def test_department_receiving_can_mark_missing(self):
        save = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'accept': [self.sample_a.sample_id],
            'missing': [self.sample_b.sample_id],
            'remarks-' + self.sample_b.sample_id: 'Tube not in cool box',
        })
        self.assertEqual(save.status_code, 302)
        self.sample_a.refresh_from_db()
        self.sample_b.refresh_from_db()
        self.assertEqual(self.sample_a.status, 'PROCESSING')
        self.assertEqual(self.sample_b.status, 'COLLECTED')
        missing_line = BatchSample.objects.get(batch_id=self.batch_id, sample=self.sample_b)
        self.assertEqual(missing_line.receive_disposition, 'MISSING')
        self.assertIn('cool box', missing_line.remarks.lower())

    def test_department_receiving_opens_by_batch_code(self):
        batch = SampleBatch.objects.get(pk=self.batch_id)
        page = self.screen.get(f'/laboratory/?stage=process&batch={batch.batch_code}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, batch.batch_code)
        self.assertContains(page, self.sample_a.sample_id)
        self.assertContains(page, f'name="accept" value="{self.sample_a.sample_id}"')

    def test_department_receiving_desk_accepts_and_can_hold(self):
        page = self.screen.get('/laboratory/?stage=process')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Department Receiving')
        self.assertContains(page, 'Pending Vacutainer Count')
        self.assertContains(page, 'Hold Count')
        self.assertContains(page, self.sample_a.sample_id)
        self.assertContains(page, 'Yellow Gel Tube')
        self.assertContains(page, 'Activity history')
        self.assertContains(page, f'name="accept" value="{self.sample_a.sample_id}"')
        self.assertContains(page, f'name="missing" value="{self.sample_a.sample_id}"')
        self.assertContains(page, f'name="reject" value="{self.sample_a.sample_id}"')
        self.assertContains(page, f'name="hold" value="{self.sample_a.sample_id}"')
        self.assertContains(page, f'name="accept" value="{self.sample_b.sample_id}"')

        held = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'hold': [self.sample_b.sample_id],
            'accept': [self.sample_a.sample_id],
            'receive_temperature': '6.0',
        })
        self.assertEqual(held.status_code, 302)
        self.sample_a.refresh_from_db()
        self.sample_b.refresh_from_db()
        self.assertEqual(self.sample_a.status, 'PROCESSING')
        self.assertEqual(self.sample_b.status, 'BATCHED')
        self.assertTrue(self.sample_a.processing_records.filter(completed_at__isnull=True).exists())
        line = BatchSample.objects.get(batch_id=self.batch_id, sample=self.sample_b)
        self.assertEqual(line.receive_disposition, 'HOLD')
        batch = SampleBatch.objects.get(pk=self.batch_id)
        self.assertEqual(batch.status, 'DISPATCHED')
        held_page = self.screen.get(f'/laboratory/?stage=process&batch={self.batch_id}')
        self.assertContains(held_page, f'name="hold" value="{self.sample_b.sample_id}"')
        self.assertContains(held_page, f'name="accept" value="{self.sample_b.sample_id}"')

    def test_accept_starts_processing_without_start_button(self):
        """Accept starts the processing clock; Start processing is not required."""
        save = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'accept': [self.sample_a.sample_id, self.sample_b.sample_id],
            'receive_temperature': '5.0',
        })
        self.assertEqual(save.status_code, 302)
        self.sample_a.refresh_from_db()
        self.sample_b.refresh_from_db()
        self.assertEqual(self.sample_a.status, 'PROCESSING')
        self.assertEqual(self.sample_b.status, 'PROCESSING')
        self.assertEqual(
            BatchSample.objects.get(batch_id=self.batch_id, sample=self.sample_a).receive_disposition,
            'ACCEPTED',
        )

        page = self.screen.get(f'/laboratory/?stage=process&batch={self.batch_id}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, self.sample_a.sample_id)
        self.assertContains(page, f'aria-label="Accept {self.sample_a.sample_id}"')
        self.assertContains(page, f'aria-label="Missing {self.sample_a.sample_id}"')
        self.assertContains(page, f'aria-label="Reject {self.sample_a.sample_id}"')
        self.assertContains(page, f'aria-label="Hold {self.sample_a.sample_id}"')
        html = page.content.decode()
        self.assertIn('checked', html)
        self.assertIn('disabled', html)
        self.assertNotContains(page, 'Start processing')
        self.assertContains(page, 'Recently received batches')
        self.assertRegex(html, r'stage=process[^>]*>[\s\S]*?<span class="badge[^"]*">\s*0\s*</span>')
        entry = self.screen.get('/laboratory/?stage=entry')
        self.assertContains(entry, self.sample_a.sample_id)

    def test_reject_returns_sample_for_rebatch(self):
        save = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'reject': [self.sample_a.sample_id],
            'accept': [self.sample_b.sample_id],
            'remarks-' + self.sample_a.sample_id: 'Clotted',
        })
        self.assertEqual(save.status_code, 302)
        self.sample_a.refresh_from_db()
        self.sample_b.refresh_from_db()
        self.assertEqual(self.sample_a.status, 'COLLECTED')
        self.assertEqual(self.sample_b.status, 'PROCESSING')
        line = BatchSample.objects.get(batch_id=self.batch_id, sample=self.sample_a)
        self.assertEqual(line.receive_disposition, 'REJECTED')
        self.assertIn('clotted', line.remarks.lower())

    def test_batched_leftovers_on_received_batch_stay_tickable(self):
        """Partial leftovers must keep enabled Accept/Missing/Reject/Hold boxes."""
        self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'process',
            'batch': self.batch_id,
            'hold': [self.sample_b.sample_id],
            'accept': [self.sample_a.sample_id],
        })
        batch = SampleBatch.objects.get(pk=self.batch_id)
        batch.status = 'RECEIVED'
        batch.save(update_fields=['status', 'updated_at'])
        self.sample_b.refresh_from_db()
        self.assertEqual(self.sample_b.status, 'BATCHED')

        page = self.screen.get('/laboratory/?stage=process')
        self.assertEqual(page.status_code, 200)
        html = page.content.decode()
        self.assertIn(f'name="accept" value="{self.sample_b.sample_id}"', html)
        self.assertIn(f'name="missing" value="{self.sample_b.sample_id}"', html)
        self.assertIn(f'name="reject" value="{self.sample_b.sample_id}"', html)
        self.assertIn(f'name="hold" value="{self.sample_b.sample_id}"', html)
        self.assertContains(page, 'Save')


class CrossCentreBatchReceivingTests(TestCase):
    """Batch Receiving is only for tubes routed to a different processing centre."""

    def setUp(self):
        self.user = User.objects.create_user(
            username='cross.recv', email='cross.recv@example.test', password='Strong-test-password-2026!',
        )
        self.user.groups.add(Group.objects.get_or_create(name='Laboratory Scientist')[0])
        self.origin = Centre.objects.create(code='IND', name='Independence Layout')
        self.proc = Centre.objects.create(code='NWS', name='NOWAS')
        for centre in (self.origin, self.proc):
            UserCentreAccess.objects.create(user=self.user, centre=centre, can_view=True, can_edit=True)
        SampleCodeConfig.objects.create(centre=self.origin, numeric_code='3')
        SampleCodeConfig.objects.create(centre=self.proc, numeric_code='2')
        patient = Patient.objects.create(first_name='Cross', last_name='Route', phone_number='08011112222')
        visit = Visit.objects.create(patient=patient, centre=self.origin, registered_by=self.user)
        group = ServiceGroup.objects.create(name='Haematology', code='1')
        self.test = Test.objects.create(
            code='CBCX', name='CBC Cross', department='HAEMATOLOGY', department_code='1',
            service_group=group, specimen='EDTA', container='EDTA (lavender)',
        )
        order = LabOrder.objects.create(visit=visit, test=self.test, price='5500')
        # Processing centre = NOWAS, registration = IND → Batch Receiving at NOWAS.
        self.sample = Sample.objects.create(
            order=order, centre=self.proc, status='COLLECTED', specimen_type='EDTA',
        )
        self.api = APIClient()
        self.api.force_authenticate(self.user)
        created = self.api.post(
            '/api/sample-batches/',
            {
                'centre': str(self.proc.pk),
                'department': 'HAEMATOLOGY',
                'sample_ids': [self.sample.sample_id],
            },
            format='json',
        )
        self.assertEqual(created.status_code, 201, created.data)
        self.batch_id = created.data['id']
        sent = self.api.post(f'/api/sample-batches/{self.batch_id}/dispatch/', {}, format='json')
        self.assertEqual(sent.status_code, 200)
        self.screen = Client()
        self.screen.force_login(self.user)

    def test_cross_centre_batch_shows_on_batch_receiving_not_department(self):
        receive = self.screen.get(f'/laboratory/?stage=receive&batch={self.batch_id}')
        self.assertEqual(receive.status_code, 200)
        self.assertContains(receive, 'Batch Receiving')
        self.assertContains(receive, 'Inbound only')
        self.assertContains(receive, f'name="accept" value="{self.sample.sample_id}"')

        process = self.screen.get(f'/laboratory/?stage=process&batch={self.batch_id}')
        self.assertEqual(process.status_code, 200)
        # Cross-centre tubes must not be actionable on Department Receiving.
        self.assertNotContains(process, f'name="accept" value="{self.sample.sample_id}"')
        self.assertContains(process, 'Same-centre batches only')

    def test_batch_receiving_accept_starts_processing(self):
        save = self.screen.post('/laboratory/', {
            'action': 'receive_desk',
            'stage': 'receive',
            'batch': self.batch_id,
            'accept': [self.sample.sample_id],
            'receive_temperature': '4.0',
        })
        self.assertEqual(save.status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.status, 'PROCESSING')
        line = BatchSample.objects.get(batch_id=self.batch_id, sample=self.sample)
        self.assertEqual(line.receive_disposition, 'ACCEPTED')
        entry = self.screen.get('/laboratory/?stage=entry')
        self.assertContains(entry, self.sample.sample_id)
