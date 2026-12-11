"""Batch Generation Recollect flags unsuitable tubes for phlebotomy redraw."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client, TestCase

from core.models import Centre, UserCentreAccess
from laboratory.models import LabOrder, LabResult, Sample, SampleCodeConfig, ServiceGroup, Test
from patients.models import Patient, Visit

User = get_user_model()


class BatchGenerationRecollectTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='batch.recoll', email='batch.recoll@example.test',
            password='Strong-test-password-2026!',
        )
        group = Group.objects.get_or_create(name='Laboratory Scientist')[0]
        self.user.groups.add(group)
        ct = ContentType.objects.get_for_model(LabResult)
        for codename in (
            'access_lab_batch', 'access_lab_receive', 'access_lab_process',
            'access_lab_entry', 'access_lab_review', 'access_lab_auth',
            'access_lab_release', 'access_lab_overview',
        ):
            perm = Permission.objects.get(content_type=ct, codename=codename)
            group.permissions.add(perm)
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        UserCentreAccess.objects.create(user=self.user, centre=self.centre, can_view=True, can_edit=True)
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='2')
        patient = Patient.objects.create(
            first_name='Ada', last_name='Recollect', phone_number='08055556666', sex='Female',
        )
        visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.user)
        group_sg = ServiceGroup.objects.create(name='Haematology', code='1')
        test = Test.objects.create(
            code='CBC', name='Complete Blood Count', department='HAEMATOLOGY',
            department_code='1', service_group=group_sg, specimen='EDTA whole blood',
        )
        order = LabOrder.objects.create(visit=visit, test=test, price='5500')
        self.sample = Sample.objects.create(
            order=order, centre=self.centre, status='COLLECTED', specimen_type='EDTA whole blood',
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_batch_desk_shows_working_recollect_control(self):
        page = self.client.get('/laboratory/?stage=batch')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Recollect')
        self.assertContains(page, f'name="recollect_ids"')
        self.assertContains(page, self.sample.sample_id)
        self.assertNotContains(page, 'disabled aria-label="Recollection')

    def test_recollect_flag_moves_sample_to_phlebotomy_queue(self):
        response = self.client.post('/laboratory/', {
            'action': 'batch',
            'stage': 'batch',
            'centre': str(self.centre.pk),
            'recollect_ids': [self.sample.sample_id],
            f'remarks-{self.sample.sample_id}': 'Haemolysed — redraw required',
        })
        self.assertEqual(response.status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.status, 'REJECTED')
        self.assertEqual(self.sample.disposition, 'UNSUITABLE')
        self.assertEqual(self.sample.rejection_reason, 'Haemolysed — redraw required')
        self.assertEqual(self.sample.corrective_action, 'Recollection requested at batch generation')
        self.assertEqual(self.sample.rejected_by_id, self.user.pk)

        # Flagged sample leaves the collected batch desk (flash may still mention the id).
        batch_page = self.client.get('/laboratory/?stage=batch')
        self.assertContains(batch_page, 'No collected samples ready to batch')
        self.assertEqual(list(batch_page.context['desk_rows']), [])

    def test_recollect_without_remarks_is_rejected(self):
        response = self.client.post('/laboratory/', {
            'action': 'batch',
            'stage': 'batch',
            'centre': str(self.centre.pk),
            'recollect_ids': [self.sample.sample_id],
        })
        self.assertEqual(response.status_code, 302)
        self.sample.refresh_from_db()
        self.assertEqual(self.sample.status, 'COLLECTED')
        self.assertEqual(self.sample.disposition, '')
