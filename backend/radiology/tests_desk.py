from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase
from django.utils import formats, timezone
from rest_framework.test import APIClient

from core.models import Centre, UserCentreAccess
from inventory.models import ConsumableDepartment, ReagentSku
from inventory.services import receive_stock
from patients.models import Patient, Visit
from radiology.desk import release_expired_assignments
from radiology.models import ExamSupplyUse, ImagingModality, ImagingOrder, RadiologyDeskSetting, RadiologyExam

User = get_user_model()


class RadiologyDeskTests(TestCase):
    def setUp(self):
        self.tech = User.objects.create_user(username='tech.only', email='tech.only@example.test', password='A-long-unique-password-2026!')
        self.rad = User.objects.create_user(username='rad.only', email='rad.only@example.test', password='A-long-unique-password-2026!')
        self.other = User.objects.create_user(username='desk.other', email='desk.other@example.test', password='A-long-unique-password-2026!')
        self.tech.groups.add(Group.objects.get_or_create(name='Radiographer')[0])
        self.rad.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        self.other.groups.add(Group.objects.get_or_create(name='Front Desk')[0])
        self.centre = Centre.objects.create(code='DSK', name='Desk Centre')
        for person in (self.tech, self.rad, self.other):
            UserCentreAccess.objects.create(
                user=person, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
            )
        patient = Patient.objects.create(first_name='Ada', last_name='Bello', phone_number='08000000222')
        visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.tech)
        modality = ImagingModality.objects.create(centre=self.centre, code='CT1', name='CT', modality_type='CT')
        self.order = ImagingOrder.objects.create(visit=visit, modality=modality, requested_by=self.tech)
        self.exam = RadiologyExam.objects.create(order=self.order, status='ASSIGNED')
        self.client = APIClient()
        self.sku = ReagentSku.objects.create(
            centre=self.centre, department=ConsumableDepartment.RADIOLOGY,
            sku_code='DSK-FILM', name='Film', unit='sheet', reorder_level=Decimal('1'),
        )
        receive_stock(sku=self.sku, quantity=50, user=self.tech)

    def _end_payload(self, radiologist=None, quantity=1):
        return {
            'supplies': [{'name': self.sku.name, 'quantity': quantity, 'sku': str(self.sku.pk)}],
        }

    def _assign(self, radiologist=None):
        person = radiologist or self.rad
        self.client.force_authenticate(self.tech)
        return self.client.post(
            f'/api/imaging-orders/{self.order.pk}/assign-radiologist/',
            {'radiologist': str(person.pk)}, format='json',
        )

    def test_only_radiographers_can_be_assigned_and_start(self):
        self.client.force_authenticate(self.tech)
        denied = self.client.post(f'/api/imaging-orders/{self.order.pk}/assign/', {'radiographer': self.rad.pk}, format='json')
        self.assertEqual(denied.status_code, 400)
        started = self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(started.status_code, 200)
        blocked = self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', {
            'radiologist': self.rad.pk,
            'supplies': [],
        }, format='json')
        self.assertEqual(blocked.status_code, 400)
        ended = self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(quantity=2), format='json')
        self.assertEqual(ended.status_code, 200, ended.content)
        self.assertEqual(ExamSupplyUse.objects.filter(exam=self.exam).count(), 1)
        self.exam.refresh_from_db()
        self.assertIsNotNone(self.exam.ended_at)
        self.assertGreaterEqual(int((self.exam.ended_at - self.exam.started_at).total_seconds()), 0)

    def test_radiologist_queue_waits_for_pacs_and_accept_window(self):
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        ended = self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.assertEqual(ended.status_code, 200, ended.content)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)
        screen = Client()
        screen.force_login(self.rad)
        hidden = screen.get('/radiology/')
        self.assertContains(hidden, 'No studies have been uploaded to PACS yet')
        self.assertNotContains(hidden, self.order.visit.visit_id)
        self.client.force_authenticate(self.tech)
        uploaded = self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self.assertEqual(uploaded.status_code, 200)
        still_hidden = screen.get('/radiology/')
        self.assertNotContains(still_hidden, self.order.visit.visit_id)
        assigned = self._assign()
        self.assertEqual(assigned.status_code, 200, assigned.content)
        visible = screen.get('/radiology/')
        self.assertContains(visible, self.order.visit.visit_id)
        self.assertContains(visible, 'Templates')
        self.client.force_authenticate(self.rad)
        RadiologyDeskSetting.objects.update_or_create(pk=1, defaults={'accept_minutes': 15})
        self.exam.refresh_from_db()
        self.exam.radiologist_assigned_at = timezone.now() - timedelta(minutes=20)
        self.exam.save(update_fields=['radiologist_assigned_at'])
        self.assertEqual(release_expired_assignments(), 1)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)

    def test_radiologist_can_search_the_worklist_by_patient_name(self):
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self._assign()
        screen = Client()
        screen.force_login(self.rad)
        page = screen.get('/radiology/')
        self.assertContains(page, 'Patient name')
        found = screen.get('/radiology/', {'patient': 'Bello'})
        self.assertContains(found, self.order.visit.visit_id)
        full = screen.get('/radiology/', {'patient': 'Ada Bello'})
        self.assertContains(full, self.order.visit.visit_id)
        missing = screen.get('/radiology/', {'patient': 'Nobody'})
        self.assertNotContains(missing, self.order.visit.visit_id)

    def test_radiologist_worklist_shows_only_studies_assigned_to_them(self):
        other = User.objects.create_user(username='rad.peer', email='rad.peer@example.test', password='A-long-unique-password-2026!')
        other.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        UserCentreAccess.objects.create(user=other, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self._assign()
        screen = Client()
        screen.force_login(self.rad)
        mine = screen.get('/radiology/')
        self.assertContains(mine, 'Ada')
        self.assertContains(mine, 'Date and time')
        self.assertContains(mine, formats.date_format(timezone.localtime(self.order.created_at), 'd M Y, H:i'))
        screen.force_login(other)
        peer = screen.get('/radiology/')
        self.assertNotContains(peer, 'Ada')
        self.assertNotContains(peer, self.order.visit.visit_id)

    def test_reassignment_stays_closed_until_the_accept_window_elapses(self):
        other = User.objects.create_user(username='rad.two', email='rad.two@example.test', password='A-long-unique-password-2026!')
        other.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        UserCentreAccess.objects.create(user=other, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        ended = self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.assertEqual(ended.status_code, 200)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)
        blocked = self.client.post(
            f'/api/imaging-orders/{self.order.pk}/assign-radiologist/',
            {'radiologist': str(other.pk)}, format='json',
        )
        self.assertEqual(blocked.status_code, 400)
        uploaded = self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self.assertEqual(uploaded.status_code, 200)
        first = self._assign()
        self.assertEqual(first.status_code, 200, first.content)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, self.rad.pk)
        self.assertIsNotNone(self.exam.radiologist_assigned_at)
        still = self.client.post(
            f'/api/imaging-orders/{self.order.pk}/assign-radiologist/',
            {'radiologist': str(other.pk)}, format='json',
        )
        self.assertEqual(still.status_code, 400)
        RadiologyDeskSetting.objects.update_or_create(pk=1, defaults={'accept_minutes': 15})
        self.exam.radiologist_assigned_at = timezone.now() - timedelta(minutes=20)
        self.exam.save(update_fields=['radiologist_assigned_at'])
        opened = self.client.post(
            f'/api/imaging-orders/{self.order.pk}/assign-radiologist/',
            {'radiologist': str(other.pk)}, format='json',
        )
        self.assertEqual(opened.status_code, 200)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, other.pk)
        self.assertIsNone(self.exam.returned_at)

    def test_expired_study_returns_to_the_performing_radiographer(self):
        from radiology.models import RadiologistAcceptRecord

        other = User.objects.create_user(username='rad.three', email='rad.three@example.test', password='A-long-unique-password-2026!')
        other.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        UserCentreAccess.objects.create(user=other, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self._assign()
        RadiologyDeskSetting.objects.update_or_create(pk=1, defaults={'accept_minutes': 15})
        self.exam.refresh_from_db()
        self.exam.radiologist_assigned_at = timezone.now() - timedelta(minutes=20)
        self.exam.save(update_fields=['radiologist_assigned_at'])
        self.client.force_authenticate(self.rad)
        denied = self.client.post(
            f'/api/imaging-orders/{self.order.pk}/assign-radiologist/',
            {'radiologist': str(other.pk)}, format='json',
        )
        self.assertEqual(denied.status_code, 400)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)
        self.assertIsNotNone(self.exam.returned_at)
        self.assertTrue(RadiologistAcceptRecord.objects.filter(exam=self.exam, radiologist=self.rad, outcome='MISSED').exists())
        screen = Client()
        screen.force_login(self.tech)
        returned = screen.get('/radiology/')
        self.assertContains(returned, 'Ada')
        self.assertContains(returned, 'Returned for reassignment')
        self.assertContains(returned, 'Reassign To Radiologist')
        screen.force_login(self.rad)
        hidden = screen.get('/radiology/')
        self.assertNotContains(hidden, self.order.visit.visit_id)
        self.assertNotContains(hidden, 'Reassign To Radiologist')
        admin = User.objects.create_superuser(username='perf.admin', email='perf.admin@example.test', password='A-long-unique-password-2026!')
        screen.force_login(admin)
        performance = screen.get('/radiology/performance/')
        self.assertEqual(performance.status_code, 200)
        self.assertContains(performance, 'rad.only')
        self.assertContains(performance, 'Not accepted in time')
        self.assertContains(performance, 'Download CSV')
        filtered = screen.get('/radiology/performance/', {'outcome': 'MISSED', 'q': self.order.visit.visit_id})
        self.assertEqual(filtered.status_code, 200)
        self.assertContains(filtered, self.order.visit.visit_id)
        accepted_only = screen.get('/radiology/performance/', {'outcome': 'ACCEPTED'})
        self.assertEqual(accepted_only.status_code, 200)
        self.assertNotContains(accepted_only, self.order.visit.visit_id)
        csv_export = screen.get('/radiology/performance/', {'export': 'csv', 'outcome': 'MISSED'})
        self.assertEqual(csv_export.status_code, 200)
        self.assertIn(b'Not accepted in time', csv_export.content)
        self.assertIn(self.order.visit.visit_id.encode(), csv_export.content)

    def test_radiographer_cannot_start_a_second_exam(self):
        from radiology.desk import EXAM_IN_PROCESS

        self.client.force_authenticate(self.tech)
        started = self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(started.status_code, 200)
        patient = Patient.objects.create(first_name='Bola', last_name='Ade', phone_number='08000000223')
        visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.tech)
        order = ImagingOrder.objects.create(visit=visit, modality=self.order.modality, requested_by=self.tech)
        other = RadiologyExam.objects.create(order=order, status='ASSIGNED')
        blocked = self.client.post(f'/api/radiology-exams/{other.pk}/start/', {}, format='json')
        self.assertEqual(blocked.status_code, 400)
        self.assertIn(EXAM_IN_PROCESS, str(blocked.data))
        other.refresh_from_db()
        self.assertEqual(other.status, 'ASSIGNED')
        screen = Client()
        screen.force_login(self.tech)
        page = screen.get('/radiology/')
        self.assertContains(page, 'data-exam-busy="1"')
        self.assertContains(page, EXAM_IN_PROCESS)
        posted = screen.post('/radiology/', {'action': 'start', 'exam': str(other.pk)}, follow=True)
        self.assertContains(posted, EXAM_IN_PROCESS)

    def test_selecting_a_published_template_loads_into_the_report(self):
        from radiology.models import RadiologyReportTemplate
        from radiology.templates_svc import publish_template

        template = RadiologyReportTemplate.objects.create(
            modality_type='CT', name='Desk Ultrasound', body_part='Abdomen',
            scope='PLATFORM', status='DRAFT', visibility='PUBLIC',
            body_html='<p><strong>EXAM:</strong> desk-template-marker ultrasound</p><p><strong>FINDINGS:</strong> Findings:</p>',
            findings_boilerplate='Findings:',
        )
        publish_template(template, self.rad)
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self._assign()
        screen = Client()
        screen.force_login(self.rad)
        waiting = screen.get('/radiology/')
        self.assertContains(waiting, 'Awaiting acceptance')
        self.assertContains(waiting, 'rad-status-await')
        self.assertContains(waiting, 'btn-rad-accept')
        self.client.force_authenticate(self.rad)
        accepted = self.client.post(f'/api/radiology-exams/{self.exam.pk}/accept/', {}, format='json')
        self.assertEqual(accepted.status_code, 200)
        page = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertContains(page, 'Desk Ultrasound')
        self.assertContains(page, 'desk-template-marker')
        self.assertContains(page, 'id="report-template"')
        self.assertContains(page, 'Ready to report')
        self.assertContains(page, 'rad-status-ready')
        self.assertContains(page, 'btn-rad-open')
        saved = screen.post('/radiology/', {
            'action': 'draft',
            'exam': str(self.exam.pk),
            'template': str(template.pk),
            'findings': template.body_html,
            'indication': 'Pain',
        })
        self.assertEqual(saved.status_code, 302)
        again = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertContains(again, 'desk-template-marker')
        self.assertContains(again, 'Ready to report')

    def test_admin_sees_the_assignee_and_can_move_an_unreported_study(self):
        from radiology.models import RadiologyReport
        self.rad.first_name = 'Ada'
        self.rad.last_name = 'Okeke'
        self.rad.save(update_fields=['first_name', 'last_name'])
        peer = User.objects.create_user(username='rad.peer2', email='rad.peer2@example.test', password='A-long-unique-password-2026!')
        peer.first_name = 'Chinedu'
        peer.last_name = 'Eze'
        peer.save(update_fields=['first_name', 'last_name'])
        peer.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        UserCentreAccess.objects.create(user=peer, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        when = timezone.now()
        self.exam.assigned_radiologist = self.rad
        self.exam.radiologist_assigned_at = when
        self.exam.accepted_at = when
        self.exam.pacs_uploaded_at = when
        self.exam.status = 'ACQUIRED'
        self.exam.save()
        admin = User.objects.create_superuser(
            username='rad.admin', email='rad.admin@example.test', password='A-long-unique-password-2026!',
        )
        screen = Client()
        screen.force_login(admin)
        page = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertContains(page, 'Assigned to Ada Okeke')
        self.assertContains(page, 'Reassign To Radiologist')
        self.assertNotContains(page, '>Assign To Radiologist<')
        self.assertContains(page, formats.date_format(timezone.localtime(when), 'd M Y, H:i'))
        self.assertContains(page, 'Retrieve study')
        tech = Client()
        tech.force_login(self.tech)
        held = tech.post('/radiology/', {
            'action': 'assign_radiologist', 'order': str(self.order.pk), 'radiologist': str(peer.pk),
        }, follow=True)
        self.assertContains(held, 'already been accepted')
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, self.rad.pk)
        moved = screen.post('/radiology/', {
            'action': 'assign_radiologist', 'order': str(self.order.pk), 'radiologist': str(peer.pk),
        })
        self.assertEqual(moved.status_code, 302)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, peer.pk)
        self.assertIsNone(self.exam.accepted_at)
        RadiologyReport.objects.create(
            exam=self.exam, author=peer, status='FINAL', findings='Finding', impression='Impression',
        )
        blocked = screen.post('/radiology/', {
            'action': 'retrieve_radiologist', 'order': str(self.order.pk),
        }, follow=True)
        self.assertContains(blocked, 'already been reported')
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, peer.pk)

    def test_assign_control_stays_hidden_until_pacs_upload(self):
        admin = User.objects.create_superuser(
            username='rad.admin2', email='rad.admin2@example.test', password='A-long-unique-password-2026!',
        )
        screen = Client()
        screen.force_login(admin)
        waiting = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertNotContains(waiting, 'Assign To Radiologist')
        self.assertNotContains(waiting, 'Reassign To Radiologist')
        self.exam.status = 'ACQUIRED'
        self.exam.pacs_uploaded_at = timezone.now()
        self.exam.save(update_fields=['status', 'pacs_uploaded_at', 'updated_at'])
        uploaded = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertContains(uploaded, 'Assign To Radiologist')
        self.assertNotContains(uploaded, 'Reassign To Radiologist')

    def test_assigned_radiologist_can_reject_and_it_is_on_the_performance_page(self):
        from radiology.models import RadiologistAcceptRecord
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self._assign()
        screen = Client()
        screen.force_login(self.rad)
        waiting = screen.get('/radiology/')
        self.assertContains(waiting, 'Reject')
        other = User.objects.create_user(username='rad.notmine', email='rad.notmine@example.test', password='A-long-unique-password-2026!')
        other.groups.add(Group.objects.get_or_create(name='Radiologist')[0])
        UserCentreAccess.objects.create(user=other, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        self.client.force_authenticate(other)
        denied = self.client.post(f'/api/radiology-exams/{self.exam.pk}/reject/', {}, format='json')
        self.assertEqual(denied.status_code, 403)
        self.client.force_authenticate(self.rad)
        rejected = self.client.post(f'/api/radiology-exams/{self.exam.pk}/reject/', {'reason': 'Images are incomplete'}, format='json')
        self.assertEqual(rejected.status_code, 200, rejected.content)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)
        self.assertIsNotNone(self.exam.returned_at)
        self.assertTrue(RadiologistAcceptRecord.objects.filter(exam=self.exam, radiologist=self.rad, outcome='REJECTED').exists())
        admin = User.objects.create_superuser(username='reject.admin', email='reject.admin@example.test', password='A-long-unique-password-2026!')
        screen.force_login(admin)
        page = screen.get('/radiology/performance/', {'outcome': 'REJECTED', 'q': 'Bello'})
        self.assertContains(page, 'Rejected')
        self.assertContains(page, 'Ada Bello')
        self.assertContains(page, self.order.visit.visit_id)

    def test_any_role_with_the_reassign_privilege_can_retrieve_and_reassign(self):
        from radiology.models import RadiologistAcceptRecord
        self.client.force_authenticate(self.tech)
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', self._end_payload(), format='json')
        self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        assigned = self._assign()
        self.assertEqual(assigned.status_code, 200, assigned.content)
        screen = Client()
        screen.force_login(self.other)
        denied = screen.post('/radiology/', {
            'action': 'retrieve_radiologist', 'order': str(self.order.pk),
        })
        self.assertEqual(denied.status_code, 403)
        privilege = Permission.objects.get(codename='reassign_radiologist', content_type__app_label='radiology')
        self.other.user_permissions.add(privilege)
        screen.force_login(self.other)
        page = screen.get(f'/radiology/?study={self.order.pk}')
        self.assertContains(page, 'Retrieve study')
        self.assertContains(page, 'Reassign To Radiologist')
        retrieved = screen.post('/radiology/', {
            'action': 'retrieve_radiologist', 'order': str(self.order.pk),
        })
        self.assertEqual(retrieved.status_code, 302)
        self.exam.refresh_from_db()
        self.assertIsNone(self.exam.assigned_radiologist_id)
        peer = User.objects.create_user(username='rad.reassign', email='rad.reassign@example.test', password='A-long-unique-password-2026!')
        peer.groups.add(Group.objects.get(name='Radiologist'))
        UserCentreAccess.objects.create(user=peer, centre=self.centre, can_view=True, can_edit=True, can_approve=True)
        moved = screen.post('/radiology/', {
            'action': 'assign_radiologist', 'order': str(self.order.pk), 'radiologist': str(peer.pk),
        })
        self.assertEqual(moved.status_code, 302)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.assigned_radiologist_id, peer.pk)
        self.assertFalse(RadiologistAcceptRecord.objects.filter(exam=self.exam, outcome='MISSED').exists())
