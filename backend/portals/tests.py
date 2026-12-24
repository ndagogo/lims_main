from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import Client, SimpleTestCase, TestCase, override_settings

from portals.access import issue_portal_password

from core.models import Centre, UserCentreAccess
from laboratory.models import LabOrder, LabResult, Sample, SampleCodeConfig, ServiceGroup, Test
from patients.models import Patient, Visit
from billing.models import Invoice, Payment
from portals.models import PortalRequest
from radiology.models import ImagingModality, ImagingOrder, ImagingProcedure, RadiologyExam, RadiologyReport


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class PatientPortalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='2')
        self.adult = Patient.objects.create(
            first_name='Ada', last_name='Okeke', phone_number='8011111111',
            date_of_birth=date(1990, 4, 4), notify_sms=True, email='ada@example.test',
        )
        self.shared = Patient.objects.create(
            first_name='Chidi', last_name='Okeke', phone_number='8011111111',
            date_of_birth=date(1988, 2, 2), notify_sms=True,
        )
        self.minor = Patient.objects.create(
            first_name='Junior', last_name='Okeke', phone_number='8011111111',
            date_of_birth=date(2016, 6, 1),
            guardian_name='Ada Okeke', guardian_relationship='Mother', guardian_phone='8099999999',
        )
        self.visit = Visit.objects.create(patient=self.adult, centre=self.centre)
        invoice = Invoice.objects.create(visit=self.visit, total=Decimal('2000.00'), status='UNPAID')
        self.payment = Payment.objects.create(invoice=invoice, amount=Decimal('2000.00'), method='CASH')
        group = ServiceGroup.objects.create(name='Haematology', code='1')
        test = Test.objects.create(code='CBC', name='Complete Blood Count', department='PATHOLOGY', department_code='1', service_group=group)
        order = LabOrder.objects.create(visit=self.visit, test=test, price='2000')
        sample = Sample.objects.create(order=order, centre=self.centre, status='RELEASED')
        self.result = LabResult.objects.create(sample=sample, status='RELEASED', narrative='Within range')
        other_visit = Visit.objects.create(patient=self.shared, centre=self.centre)
        other_order = LabOrder.objects.create(visit=other_visit, test=test, price='10')
        other_sample = Sample.objects.create(order=other_order, centre=self.centre, status='RELEASED')
        self.other_result = LabResult.objects.create(sample=other_sample, status='RELEASED', narrative='Secret other patient')
        self.passwords = {}
        for patient in (self.adult, self.shared, self.minor):
            self.passwords[patient.pk] = issue_portal_password(patient)
            patient.portal_password_must_change = False
            patient.save(update_fields=['portal_password_must_change'])

    def _login(self, patient, **extra):
        data = {'uhid': patient.uhid, 'password': self.passwords[patient.pk]}
        data.update(extra)
        return self.client.post('/portals/patient/login/', data)

    def test_phone_number_does_not_open_every_matching_patient(self):
        response = self.client.post('/portals/patient/login/', {'phone_number': '8011111111'})
        self.assertContains(response, 'phone number alone cannot open results')
        self.assertNotIn('portal_token', self.client.session)

    def test_adult_sees_only_their_released_result_receipt_and_can_request_help(self):
        self.assertEqual(self._login(self.adult).status_code, 302)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, self.adult.uhid)
        self.assertContains(home, self.payment.receipt_number)
        self.assertContains(home, 'Complete Blood Count')
        self.assertNotContains(home, 'Secret other patient')
        self.assertNotContains(home, self.shared.uhid)
        blocked = self.client.get(f'/portals/patient/results/{self.other_result.pk}/')
        self.assertEqual(blocked.status_code, 404)
        own = self.client.get(f'/portals/patient/results/{self.result.pk}/')
        self.assertContains(own, 'Within range')
        saved = self.client.post('/portals/patient/preferences/', {'notify_email': '1', 'email': 'ada@example.test'})
        self.assertEqual(saved.status_code, 302)
        self.adult.refresh_from_db()
        self.assertTrue(self.adult.notify_email)
        self.assertFalse(self.adult.notify_sms)
        asked = self.client.post('/portals/patient/requests/', {'kind': 'CORRECTION', 'message': 'Please check the spelling of my name.', 'visit': str(self.visit.pk)})
        self.assertEqual(asked.status_code, 302)
        self.assertTrue(PortalRequest.objects.filter(patient=self.adult, kind='CORRECTION').exists())

    def test_minor_signs_in_with_the_portal_password(self):
        accepted = self._login(self.minor)
        self.assertEqual(accepted.status_code, 302)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, self.minor.uhid)
        self.assertNotContains(home, self.adult.first_name)

    def test_patient_can_download_only_their_receipt(self):
        self.assertEqual(self._login(self.adult).status_code, 302)
        own = self.client.get(f'/portals/patient/receipts/{self.payment.pk}/pdf/')
        self.assertEqual(own.status_code, 200)
        self.assertEqual(own['Content-Type'], 'application/pdf')
        self.assertTrue(own.content.startswith(b'%PDF'))
        self.assertEqual(self._login(self.shared).status_code, 302)
        denied = self.client.get(f'/portals/patient/receipts/{self.payment.pk}/pdf/')
        self.assertEqual(denied.status_code, 404)

    def test_support_desk_routes_and_hides_internal_notes(self):
        User = get_user_model()
        agent = User.objects.create_user(username='support.agent', email='support.agent@example.test', password='A-long-unique-password-2026!')
        agent.user_permissions.add(Permission.objects.get(codename='patient_support', content_type__app_label='portals'))
        UserCentreAccess.objects.create(user=agent, centre=self.centre, can_view=True)
        self._login(self.adult)
        sent = self.client.post('/portals/patient/requests/', {
            'kind': 'CORRECTION',
            'message': 'Please check the spelling of my name.',
            'visit': str(self.visit.pk),
        })
        self.assertEqual(sent.status_code, 302)
        row = PortalRequest.objects.get(patient=self.adult, kind='CORRECTION')
        self.assertTrue(row.reference.startswith('SUP-'))
        staff = Client()
        staff.force_login(agent)
        desk = staff.get('/support/')
        self.assertContains(desk, row.reference)
        self.assertContains(desk, 'Patient support')
        staff.post(f'/support/{row.pk}/', {'action': 'note', 'note': 'Checked the spelling internally.'})
        staff.post(f'/support/{row.pk}/', {'action': 'reply', 'note': 'We have reviewed the spelling.'})
        self._login(self.adult)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, 'We have reviewed the spelling.')
        self.assertNotContains(home, 'Checked the spelling internally.')
        export = staff.get('/support/export/?fmt=csv')
        self.assertEqual(export.status_code, 200)
        self.assertIn(row.reference.encode(), export.content)

    def test_approved_radiology_report_appears_on_the_patient_dashboard(self):
        User = get_user_model()
        author = User.objects.create_user('portal-rad', password='x')
        modality = ImagingModality.objects.create(
            centre=self.centre, code='US1', name='Ultrasound', modality_type='US',
        )
        procedure = ImagingProcedure.objects.create(
            code='THYUS', name='THYROID ULTRASOUND', modality_type='US',
        )
        order = ImagingOrder.objects.create(
            visit=self.visit, modality=modality, procedure=procedure, requested_by=author,
        )
        exam = RadiologyExam.objects.create(order=order, status='ACQUIRED', assigned_radiologist=author)
        approved = RadiologyReport.objects.create(
            exam=exam, author=author, status='APPROVED',
            findings='Thyroid lobes are normal.', impression='No focal lesion.',
        )
        draft_order = ImagingOrder.objects.create(visit=self.visit, modality=modality, requested_by=author)
        draft_exam = RadiologyExam.objects.create(order=draft_order, status='ACQUIRED', assigned_radiologist=author)
        draft = RadiologyReport.objects.create(
            exam=draft_exam, author=author, status='FINAL',
            findings='Draft finding must stay hidden.', impression='Draft impression.',
        )
        self.assertEqual(self._login(self.adult).status_code, 302)
        home = self.client.get('/portals/patient/')
        self.assertContains(home, 'THYROID ULTRASOUND')
        self.assertContains(home, f'/portals/patient/imaging/{approved.pk}/')
        self.assertNotContains(home, 'Draft finding must stay hidden.')
        self.assertNotContains(home, f'/portals/patient/imaging/{draft.pk}/')
        view = self.client.get(f'/portals/patient/imaging/{approved.pk}/')
        self.assertEqual(view.status_code, 200)
        self.assertContains(view, 'Thyroid lobes are normal.')
        hidden = self.client.get(f'/portals/patient/imaging/{draft.pk}/')
        self.assertEqual(hidden.status_code, 404)


class ImagingReportDisplayTests(SimpleTestCase):
    def test_composed_html_is_split_and_empty_impression_is_omitted(self):
        from types import SimpleNamespace
        from radiology.report_sections import patient_visible_sections
        findings = (
            '<p><strong>FINDINGS:</strong></p>Ultrasound as indicated<p></p>'
            '<p><strong>CLINICAL INFORMATION:</strong></p>Clinical history not provided.<p></p>'
            '<p><strong>TECHNIQUE:</strong></p>Real-time ultrasound with greyscale.<p></p>'
            'Findings:<p></p> Impression:<p></p>'
            '<p><strong>COMPARISON:</strong></p>No prior studies available for comparison.<p></p>'
        )
        report = SimpleNamespace(
            extra_values={
                'report_sections': [
                    {'key': 'impression', 'label': 'Impression', 'html': 'Impression:<p></p><p></p>'},
                    {'key': 'findings', 'label': 'Findings', 'html': findings},
                ],
            },
            findings=findings,
            impression='Impression:<p></p><p></p>',
            indication='',
            technique='',
            recommendations='',
            addendum='',
        )
        sections = patient_visible_sections(report)
        labels = [row['label'] for row in sections]
        self.assertEqual(labels, ['Findings', 'Clinical Information', 'Technique', 'Comparison'])
        joined = ' '.join(row['html'] for row in sections)
        self.assertIn('<p>', joined)
        self.assertNotIn('&lt;p&gt;', joined)
        self.assertIn('Ultrasound as indicated', joined)
        self.assertNotIn('Impression:', joined)
        self.assertNotIn('Findings:', joined)

    def test_script_tags_are_not_rendered(self):
        from types import SimpleNamespace
        from radiology.report_sections import patient_visible_sections
        report = SimpleNamespace(
            extra_values={},
            findings='<p>Clear study.</p><script>alert(1)</script>',
            impression='No acute finding.',
            indication='',
            technique='',
            recommendations='',
            addendum='',
        )
        sections = {row['label']: row['html'] for row in patient_visible_sections(report)}
        self.assertIn('Clear study.', sections['Findings'])
        self.assertNotIn('script', sections['Findings'].lower())
        self.assertIn('No acute finding.', sections['Impression'])
