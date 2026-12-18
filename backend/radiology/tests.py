from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.base import ContentFile
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Centre, UserCentreAccess
from patients.models import Patient, PatientDocument, Visit
from radiology.modality_templates import ensure_modality_report_templates
from radiology.models import (
    ImagingModality, ImagingOrder, RadiologyExam, RadiologyExamActivity,
    RadiologyReport, RadiologyReportTemplate,
)
from radiology.templates_svc import clone_template_version, publish_template

User = get_user_model()


def _signature_is_above_name(pdf_bytes, name):
    """The signature image bottom sits above the authenticating name."""
    import re
    from io import BytesIO

    from pypdf import PdfReader

    raw = PdfReader(BytesIO(pdf_bytes)).pages[0].get_contents().get_data().decode('latin-1', 'replace')
    name_at = raw.find(f'({name})')
    image_at = raw.rfind(' Do', 0, name_at)
    if name_at < 0 or image_at < 0:
        return False

    def image_bottom(block):
        placed = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) cm', block)
        scaled = re.findall(r'[-\d.]+ 0 0 [-\d.]+ ([-\d.]+) ([-\d.]+) cm', block)
        if scaled and float(scaled[-1][1]):
            return float(scaled[-1][1])
        if placed:
            return float(placed[-1][1])
        return None

    def text_baseline(block):
        placed = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) cm', block)
        local = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) Tm', block)
        if local and (float(local[-1][1]) > 20 or not placed):
            return float(local[-1][1])
        if placed and local:
            return float(placed[-1][1]) + float(local[-1][1])
        if placed:
            return float(placed[-1][1])
        return None

    image_y = image_bottom(raw[max(0, image_at - 220):image_at])
    name_y = text_baseline(raw[max(0, name_at - 280):name_at])
    return image_y is not None and name_y is not None and image_y > name_y


class RadiologyWorkflowTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='radiologist1', email='rad1@example.test', password='A-long-unique-password-2026!')
        self.radiographer = User.objects.create_user(username='radiographer1', email='tech1@example.test', password='A-long-unique-password-2026!')
        self.other = User.objects.create_user(username='radiologist2', email='rad2@example.test', password='A-long-unique-password-2026!')
        radiologist = Group.objects.get_or_create(name='Radiologist')[0]
        radiographer = Group.objects.get_or_create(name='Radiographer')[0]
        self.user.groups.add(radiologist)
        self.other.groups.add(radiologist)
        self.radiographer.groups.add(radiographer)
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        UserCentreAccess.objects.create(user=self.user, centre=self.centre, can_view=True, can_register=True, can_edit=True, can_approve=True)
        UserCentreAccess.objects.create(user=self.radiographer, centre=self.centre, can_view=True, can_register=True, can_edit=True, can_approve=False)
        UserCentreAccess.objects.create(user=self.other, centre=self.centre, can_view=True, can_register=True, can_edit=True, can_approve=True)
        patient = Patient.objects.create(first_name='Ada', last_name='Okafor', phone_number='08000000001')
        self.visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.user)
        self.modality = ImagingModality.objects.create(centre=self.centre, code='XR1', name='X-ray Room 1', modality_type='XRAY')
        self.order = ImagingOrder.objects.create(visit=self.visit, modality=self.modality, requested_by=self.user)
        self.exam = RadiologyExam.objects.create(
            order=self.order, assigned_radiographer=self.radiographer,
            assigned_radiologist=self.user, status='ASSIGNED',
        )
        from inventory.models import ConsumableDepartment, ReagentSku
        from inventory.services import receive_stock
        self.sku = ReagentSku.objects.create(
            centre=self.centre, department=ConsumableDepartment.RADIOLOGY,
            sku_code='FILM-A4', name='Film', unit='sheet', reorder_level=Decimal('1'),
        )
        receive_stock(sku=self.sku, quantity=10, user=self.radiographer)
        self.client = APIClient()

    def test_radiographer_must_start_and_end_exam_before_report(self):
        self.client.force_authenticate(self.radiographer)
        start = self.client.post(f'/api/radiology-exams/{self.exam.pk}/start/', {}, format='json')
        self.assertEqual(start.status_code, 200)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.status, 'IN_PROGRESS')
        self.assertTrue(RadiologyExamActivity.objects.filter(exam=self.exam, action='START_EXAM').exists())
        end = self.client.post(f'/api/radiology-exams/{self.exam.pk}/end/', {
            'acquisition_notes': 'Images acquired',
            'supplies': [{'name': 'Film', 'quantity': 2, 'sku': str(self.sku.pk)}],
        }, format='json')
        self.assertEqual(end.status_code, 200)
        self.exam.refresh_from_db()
        self.assertEqual(self.exam.status, 'ACQUIRED')
        self.assertTrue(RadiologyExamActivity.objects.filter(exam=self.exam, action='END_EXAM').exists())
        uploaded = self.client.post(f'/api/radiology-exams/{self.exam.pk}/upload-pacs/', {}, format='json')
        self.assertEqual(uploaded.status_code, 200)
        self.client.force_authenticate(self.user)
        accepted = self.client.post(f'/api/radiology-exams/{self.exam.pk}/accept/', {}, format='json')
        self.assertEqual(accepted.status_code, 200)
        create = self.client.post('/api/radiology-reports/', {
            'exam': str(self.exam.pk), 'findings': 'Clear', 'impression': 'Normal',
        }, format='json')
        self.assertEqual(create.status_code, 201)

    def test_radiographer_history_keeps_uploaded_jobs(self):
        from django.test import Client, RequestFactory
        from radiology.workspace import build_radiology_context

        self.exam.started_by = self.radiographer
        self.exam.ended_by = self.radiographer
        self.exam.pacs_uploaded_by = self.radiographer
        self.exam.pacs_uploaded_at = self.exam.updated_at
        self.exam.status = 'ACQUIRED'
        self.exam.save()
        self.order.status = 'COMPLETED'
        self.order.save(update_fields=['status'])
        factory = RequestFactory()
        active = factory.get('/radiology/')
        active.user = self.radiographer
        active_ctx = build_radiology_context(active)
        self.assertEqual(active_ctx['orders'].paginator.count, 0)
        history = factory.get('/radiology/?scope=history')
        history.user = self.radiographer
        history_ctx = build_radiology_context(history)
        self.assertEqual(history_ctx['scope'], 'history')
        self.assertEqual(history_ctx['orders'].paginator.count, 1)
        web = Client()
        web.force_login(self.radiographer)
        page = web.get('/radiology/?scope=history')
        self.assertContains(page, 'My history')
        self.assertContains(page, self.visit.visit_id)

    def test_report_blocked_until_exam_acquired(self):
        self.client.force_authenticate(self.user)
        response = self.client.post('/api/radiology-reports/', {
            'exam': str(self.exam.pk), 'findings': 'x', 'impression': 'y',
        }, format='json')
        self.assertEqual(response.status_code, 400)

    def test_only_assigned_radiologist_or_substitute_may_edit_unsigned(self):
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, findings='Initial findings', impression='Initial impression',
        )
        self.client.force_authenticate(self.other)
        denied = self.client.patch(
            f'/api/radiology-reports/{report.pk}/', {'findings': 'Changed by another author'}, format='json',
        )
        self.assertEqual(denied.status_code, 403)
        # Authorise substitute under controlled policy, then edit succeeds.
        self.client.force_authenticate(self.user)
        auth = self.client.post(f'/api/imaging-orders/{self.order.pk}/authorize-substitute/', {
            'substitute': self.other.pk, 'reason': 'On-call cover for assigned reporter',
        }, format='json')
        self.assertEqual(auth.status_code, 200, getattr(auth, 'data', auth.content))
        self.client.force_authenticate(self.other)
        ok = self.client.patch(
            f'/api/radiology-reports/{report.pk}/', {'findings': 'Edited by substitute'}, format='json',
        )
        self.assertEqual(ok.status_code, 200, getattr(ok, 'data', ok.content))
        report.refresh_from_db()
        self.assertEqual(report.findings, 'Edited by substitute')

    def test_sign_then_release_amendment_and_addendum(self):
        PatientDocument.objects.create(
            visit=self.visit, document_type='REFERRAL',
            file=ContentFile(b'%PDF-1.4\n', name='referral.pdf'), uploaded_by=self.user,
        )
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, findings='Finding', impression='Impression',
            indication='Cough', technique='PA chest',
        )
        self.client.force_authenticate(self.user)
        signed = self.client.post(f'/api/radiology-reports/{report.pk}/finalize/', {}, format='json')
        self.assertEqual(signed.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.status, 'FINAL')
        self.assertTrue(report.configuration_snapshot)
        denied = self.client.post(f'/api/radiology-reports/{report.pk}/release/', {}, format='json')
        self.assertEqual(denied.status_code, 403)
        from django.contrib.auth.models import Permission
        approve = Permission.objects.get(codename='approve_result', content_type__app_label='radiology')
        dispatch = Permission.objects.get(codename='dispatch_result', content_type__app_label='radiology')
        self.other.user_permissions.add(approve, dispatch)
        self.client.force_authenticate(self.other)
        approved = self.client.post(f'/api/radiology-reports/{report.pk}/approve/', {}, format='json')
        self.assertEqual(approved.status_code, 200, getattr(approved, 'data', approved.content))
        blocked = self.client.post(f'/api/radiology-reports/{report.pk}/release/', {}, format='json')
        self.assertEqual(blocked.status_code, 200, getattr(blocked, 'data', blocked.content))
        report.refresh_from_db()
        self.assertEqual(report.status, 'RELEASED')
        # Direct edit of signed report blocked.
        edit = self.client.patch(f'/api/radiology-reports/{report.pk}/', {'findings': 'sneak'}, format='json')
        self.assertEqual(edit.status_code, 400)
        self.client.force_authenticate(self.other)
        amendment = self.client.post(f'/api/radiology-reports/{report.pk}/override/', {
            'findings': 'Amended finding', 'reason': 'Correction after image re-review',
        }, format='json')
        self.assertEqual(amendment.status_code, 200)
        report.refresh_from_db()
        self.assertEqual(report.status, 'AMENDED')
        self.assertEqual(report.version, 2)
        self.assertEqual(report.revisions.filter(change_type='AMENDMENT').count(), 1)
        addendum = self.client.post(f'/api/radiology-reports/{report.pk}/addendum/', {
            'addendum_text': 'Additional clinical correlation noted.',
            'reason': 'Addendum after MDT discussion',
        }, format='json')
        self.assertEqual(addendum.status_code, 200, getattr(addendum, 'data', addendum.content))
        report.refresh_from_db()
        self.assertEqual(report.version, 3)
        self.assertIn('MDT', report.addendum)
        self.assertEqual(report.revisions.filter(change_type='ADDENDUM').count(), 1)

    def test_open_laboratory_workflow_does_not_block_imaging_dispatch(self):
        from unittest.mock import patch
        from billing.eligibility import assert_radiology_report_releasable
        PatientDocument.objects.create(
            visit=self.visit, document_type='REGISTRATION',
            file=ContentFile(b'%PDF-1.4\n', name='form.pdf'), uploaded_by=self.user,
        )
        self.exam.status = 'ACQUIRED'
        self.exam.pacs_uploaded_at = self.exam.updated_at
        self.exam.accepted_at = self.exam.updated_at
        self.exam.save(update_fields=['status', 'pacs_uploaded_at', 'accepted_at'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, findings='Finding', impression='Impression',
        )
        with patch('workflows.services.workflow_blocks_release', return_value='Order CBC is still at workflow step Collected.'):
            self.assertTrue(assert_radiology_report_releasable(report))
        self.client.force_authenticate(self.user)
        signed = self.client.post(f'/api/radiology-reports/{report.pk}/finalize/', {}, format='json')
        self.assertEqual(signed.status_code, 200)
        report.status = 'APPROVED'
        report.save(update_fields=['status'])
        from django.contrib.auth.models import Permission
        self.user.user_permissions.add(Permission.objects.get(codename='dispatch_result', content_type__app_label='radiology'))
        self.user = User.objects.get(pk=self.user.pk)
        self.client.force_authenticate(self.user)
        with patch('workflows.services.workflow_blocks_release', return_value='Order CBC is still at workflow step Collected.'):
            released = self.client.post(f'/api/radiology-reports/{report.pk}/release/', {}, format='json')
        self.assertEqual(released.status_code, 200, getattr(released, 'data', released.content))

    def test_imaging_order_cannot_use_another_centre_modality(self):
        other_centre = Centre.objects.create(code='IND', name='Independence')
        other_modality = ImagingModality.objects.create(
            centre=other_centre, code='XR1', name='Other X-ray', modality_type='XRAY',
        )
        self.client.force_authenticate(self.user)
        response = self.client.post(
            '/api/imaging-orders/',
            {'visit': str(self.visit.pk), 'modality': str(other_modality.pk)},
            format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_modality_specific_platform_templates(self):
        rows = ensure_modality_report_templates(publish=True)
        types = {r.modality_type for r in rows}
        self.assertTrue({'XRAY', 'CT', 'MRI', 'US', 'MAMMO'}.issubset(types))
        mammo = RadiologyReportTemplate.objects.get(modality_type='MAMMO', name='Standard Mammography', version=1)
        self.assertTrue(any(f.get('code') == 'BI_RADS' for f in mammo.extra_fields))
        self.assertTrue(mammo.indication_boilerplate)
        self.assertTrue(mammo.technique_boilerplate)
        self.assertTrue(mammo.body_html)
        self.assertEqual(mammo.body_part, 'Breast')
        personal = clone_template_version(mammo, user=self.user, personal=True, name='My Mammo')
        self.assertEqual(personal.extra_fields, mammo.extra_fields)
        self.assertEqual(personal.body_html, mammo.body_html)
        publish_template(personal, self.user)
        self.exam.status = 'ACQUIRED'
        self.exam.pacs_uploaded_at = self.exam.updated_at
        self.exam.accepted_at = self.exam.updated_at
        self.exam.order.modality.modality_type = 'MAMMO'
        self.exam.order.modality.save(update_fields=['modality_type', 'updated_at'])
        self.exam.save(update_fields=['status', 'pacs_uploaded_at', 'accepted_at'])
        self.client.force_authenticate(self.user)
        create = self.client.post('/api/radiology-reports/', {
            'exam': str(self.exam.pk), 'template': personal.pk,
        }, format='json')
        self.assertEqual(create.status_code, 201, getattr(create, 'data', create.content))
        report = RadiologyReport.objects.get(pk=create.data['id'])
        self.assertTrue(report.indication)
        self.assertIn('BI_RADS', report.extra_values)
        self.assertIn('<strong>EXAM:</strong>', report.findings)

    def test_finalize_freezes_format_and_signature_meta(self):
        from django.core.files.base import ContentFile
        from core.report_format import get_report_format

        fmt = get_report_format(self.centre)
        fmt.layout_style = 'MODERN'
        fmt.title_radiology = 'NOWAS Imaging Report'
        fmt.save()
        self.user.job_title = 'Consultant Radiologist'
        self.user.signature_title = 'Consultant Radiologist'
        self.user.qualifications = 'MBBS, FWACS'
        from io import BytesIO
        from PIL import Image as PilImage
        raw = BytesIO()
        PilImage.new('RGB', (120, 40), (20, 20, 20)).save(raw, 'PNG')
        self.user.signature.save('sig.png', ContentFile(raw.getvalue()), save=True)
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, findings='Clear lungs', impression='Normal study',
        )
        self.client.force_authenticate(self.user)
        signed = self.client.post(f'/api/radiology-reports/{report.pk}/finalize/', {}, format='json')
        self.assertEqual(signed.status_code, 200, getattr(signed, 'data', signed.content))
        report.refresh_from_db()
        snap = report.configuration_snapshot
        self.assertEqual(snap['format']['layout_style'], 'MODERN')
        self.assertEqual(snap['format']['title_radiology'], 'NOWAS Imaging Report')
        self.assertEqual(snap['authenticator']['title'], 'Consultant Radiologist')
        self.assertEqual(snap['authenticator']['qualifications'], 'MBBS, FWACS')
        self.assertTrue(snap['authenticator']['has_signature'])
        from radiology.reports import build_radiology_report_pdf
        placed = build_radiology_report_pdf(report, letterhead=False)
        self.assertTrue(_signature_is_above_name(placed, snap['authenticator']['name']))
        preview_pdf = self.client.get(f'/api/radiology-reports/{report.pk}/pdf/')
        self.assertEqual(preview_pdf.status_code, 200)
        self.assertEqual(preview_pdf['Content-Type'], 'application/pdf')
        self.assertTrue(preview_pdf.content.startswith(b'%PDF'))
        self.assertIn(b'UNVERIFIED', preview_pdf.content)
        report.status = 'APPROVED'
        report.save(update_fields=['status'])
        pdf = self.client.get(f'/api/radiology-reports/{report.pk}/pdf/')
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf['Content-Type'], 'application/pdf')
        self.assertTrue(pdf.content.startswith(b'%PDF'))
        self.assertIn(b'APPROVED', pdf.content)
        self.assertNotIn(b'UNVERIFIED', pdf.content)
        report.status = 'RELEASED'
        report.save(update_fields=['status'])
        clean = self.client.get(f'/api/radiology-reports/{report.pk}/pdf/')
        self.assertEqual(clean.status_code, 200)
        self.assertNotIn(b'UNVERIFIED', clean.content)
        self.assertNotIn(b'APPROVED', clean.content)

    def test_continuation_page_is_plain_paper(self):
        from io import BytesIO

        from pypdf import PdfReader

        from core.report_format import get_report_format
        from radiology.reports import build_radiology_report_pdf

        fmt = get_report_format(self.centre)
        fmt.title_radiology = 'NOWAS Imaging Report'
        fmt.header_text = 'Faith House Junction'
        fmt.header_clearance_mm = 28
        fmt.footer_clearance_mm = 18
        fmt.save()
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user,
            findings='The liver is normal in size and density. ' * 80,
            impression='Normal study',
        )
        pdf = build_radiology_report_pdf(report, letterhead=True)
        reader = PdfReader(BytesIO(pdf))
        self.assertGreaterEqual(len(reader.pages), 2)
        first = reader.pages[0].extract_text() or ''
        later = '\n'.join((page.extract_text() or '') for page in reader.pages[1:])
        self.assertIn('NOWAS', first)
        self.assertIn('NOWAS Imaging Report', first)
        self.assertNotIn('NOWAS Imaging Report', later)
        self.assertNotIn('Faith House Junction', later)

    def test_free_text_body_starts_on_the_first_page(self):
        from io import BytesIO

        from pypdf import PdfReader

        from radiology.reports import build_radiology_report_pdf

        body = (
            '<div>CLINICAL INDICATION</div><div>Anterior neck swelling.</div>'
            '<div>TECHNIQUE</div><div>Linear transducer.</div>'
            '<div>FINDINGS</div><div>' + ('The lobe is homogeneous. ' * 90) + '</div>'
            '<div>IMPRESSION</div><div>Sonographically normal thyroid gland.</div>'
        )
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, finalized_by=self.user,
            findings=body, impression='Normal study',
            extra_values={'report_sections': [{'key': 'findings', 'label': 'Findings', 'html': body}]},
        )
        reader = PdfReader(BytesIO(build_radiology_report_pdf(report, letterhead=False)))
        first = reader.pages[0].extract_text() or ''
        self.assertIn('Anterior neck swelling', first)
        for page in reader.pages:
            text = page.extract_text() or ''
            if 'Authenticated by' in text or 'Reported by' in text:
                self.assertIn('thyroid', text.lower())

    def test_rich_template_can_be_signed_without_a_separate_impression(self):
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        body = (
            '<p><strong>EXAM:</strong> ECG</p>'
            '<p><strong>FINDINGS:</strong> Sinus rhythm.</p>'
            '<p><strong>IMPRESSION:</strong> Normal ECG.</p>'
        )
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, findings=body, impression='',
        )
        self.client.force_authenticate(self.user)
        signed = self.client.post(f'/api/radiology-reports/{report.pk}/finalize/', {}, format='json')
        self.assertEqual(signed.status_code, 200, getattr(signed, 'data', signed.content))
        report.refresh_from_db()
        self.assertEqual(report.status, 'FINAL')
        from radiology.reports import report_can_be_signed
        plain = RadiologyReport(findings='Sinus rhythm only', impression='')
        self.assertFalse(report_can_be_signed(plain))

    def test_printed_report_aligns_identity_and_keeps_markup(self):
        from datetime import date
        from referrals.models import ReferralAttribution, ReferralDoctor

        patient = self.visit.patient
        patient.date_of_birth = date(1990, 4, 12)
        patient.sex = 'Female'
        patient.title = 'Mrs'
        patient.save(update_fields=['date_of_birth', 'sex', 'title', 'updated_at'])
        doctor = ReferralDoctor.objects.create(
            centre=self.centre, doctor_code='DR-ADA', title='Dr', first_name='Ada', last_name='Nwosu',
            facility_name='City Clinic', commission_value=0,
        )
        ReferralAttribution.objects.create(visit=self.visit, doctor=doctor, recorded_by=self.user)
        self.exam.status = 'ACQUIRED'
        self.exam.pacs_uploaded_at = self.exam.updated_at
        self.exam.accepted_at = self.exam.updated_at
        self.exam.save(update_fields=['status', 'pacs_uploaded_at', 'accepted_at'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, status='APPROVED',
            findings='<p><strong>Lungs:</strong> Clear.</p><p>Heart size is normal.</p>',
            impression='Normal chest radiograph',
        )
        self.client.force_authenticate(self.user)
        pdf = self.client.get(f'/api/radiology-reports/{report.pk}/pdf/')
        self.assertEqual(pdf.status_code, 200, pdf.content[:300])
        text = pdf.content.decode('latin-1', errors='ignore')
        self.assertIn('OKAFOR', text)
        self.assertIn('Female', text)
        self.assertIn('Dr Ada Nwosu', text)
        self.assertIn('Lungs:', text)
        self.assertIn(self.visit.visit_id, text)
        self.assertIn('X-ray', text)

    def test_pdf_markup_does_not_print_nbsp_entities(self):
        from radiology.reports import _markup, build_radiology_report_pdf

        self.assertNotIn('&nbsp;', _markup('Normal findings&nbsp;'))
        self.assertNotIn('&nbsp;', _markup('<p>Normal routine prep with full bladder.&nbsp;</p>'))
        self.assertIn('Normal findings', _markup('Normal findings&nbsp;'))

        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, status='FINAL',
            findings='<p><strong>TECHNIQUE:</strong> Normal routine prep with full bladder.&nbsp;</p>'
                     '<p><strong>FINDINGS:</strong> Liver unremarkable.</p>',
            impression='Normal findings&nbsp;',
        )
        marked_technique = _markup(
            'Normal routine prep with full bladder.&nbsp;</p>'
        )
        self.assertEqual(marked_technique, 'Normal routine prep with full bladder.')
        text = build_radiology_report_pdf(report).decode('latin-1', errors='ignore')
        self.assertNotIn('&nbsp;', text)
        self.assertNotIn('&amp;nbsp', text)
        self.assertIn('full bladder', text)
        self.assertIn('Liver unremarkable', text)
        self.assertNotIn('</p>', text)

    def test_rich_template_builder_update_and_variant(self):
        import json
        from django.test import Client
        tpl = RadiologyReportTemplate.objects.create(
            modality_type='CT', name='ABUAD RADIOLOGY', variant_name='', body_part='Abdomen',
            visibility='PUBLIC', version=1, status='DRAFT', scope='PERSONAL', owner=self.user,
            body_html='<p><strong>EXAM:</strong> CT Abdomen</p>', is_active=True,
        )
        web = Client()
        web.force_login(self.user)
        page = web.get(f'/radiology/templates/{tpl.pk}/')
        self.assertContains(page, 'id="report-sections"')
        self.assertContains(page, 'rte-add-section')
        sections = [
            {'key': 'technique', 'label': 'Technique', 'html': '<p>CT aortogram protocol</p>'},
            {'key': 'findings', 'label': 'Findings', 'html': '<p>CT Aortogram of the abdomen. <em>Italic note</em></p>'},
            {'key': 'impression', 'label': 'Impression', 'html': '<p>Normal study</p>'},
        ]
        update = web.post(f'/radiology/templates/{tpl.pk}/', {
            'action': 'update',
            'name': 'ABUAD RADIOLOGY',
            'variant_name': 'Adult',
            'modality_type': 'CT',
            'body_part': 'Abdomen',
            'visibility': 'PUBLIC',
            'is_active': 'on',
            'report_sections': json.dumps(sections),
        })
        self.assertEqual(update.status_code, 302)
        tpl.refresh_from_db()
        self.assertEqual(tpl.variant_name, 'Adult')
        self.assertEqual([row['key'] for row in tpl.report_sections], ['technique', 'findings', 'impression'])
        self.assertIn('Aortogram', tpl.body_html)
        self.assertIn('<em>Italic note</em>', tpl.body_html)
        variant_sections = [
            {'key': 'findings', 'label': 'Findings', 'html': '<p><u>Underlined paediatric variant</u></p>'},
        ]
        variant = web.post(f'/radiology/templates/{tpl.pk}/', {
            'action': 'save_variant',
            'name': 'ABUAD RADIOLOGY',
            'variant_name': 'Paediatric',
            'modality_type': 'CT',
            'body_part': 'Abdomen',
            'visibility': 'PRIVATE',
            'is_active': 'on',
            'report_sections': json.dumps(variant_sections),
        })
        self.assertEqual(variant.status_code, 302)
        clone = RadiologyReportTemplate.objects.filter(
            owner=self.user, name='ABUAD RADIOLOGY', variant_name='Paediatric',
        ).exclude(pk=tpl.pk).first()
        self.assertIsNotNone(clone)
        self.assertEqual(clone.visibility, 'PRIVATE')
        self.assertIn('Underlined', clone.body_html)
        self.assertEqual(clone.report_sections[0]['key'], 'findings')
        tpl.refresh_from_db()
        self.assertEqual(tpl.variant_name, 'Adult')  # original unchanged by save_variant

    def test_patient_name_and_uhid_column_fits_one_line(self):
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfbase.pdfmetrics import stringWidth

        from radiology.reports import _identity_columns, build_radiology_report_pdf

        patient = self.visit.patient
        patient.title = 'Mr'
        patient.first_name = 'ANSLEM'
        patient.last_name = 'CHIDERA'
        patient.uhid = 'DIGITALIMAG0000000090'
        patient.save(update_fields=['title', 'first_name', 'last_name', 'uhid'])
        inner = A4[0] - (2 * 16 * mm) - 12
        _label, left_value, _rlabel, _rvalue, id_size = _identity_columns(
            inner, 'Helvetica', 'Helvetica-Bold', 10,
        )
        self.assertGreaterEqual(left_value, stringWidth(patient.uhid, 'Helvetica', id_size) + 12)
        self.assertGreaterEqual(left_value, stringWidth('Mr CHIDERA, ANSLEM', 'Helvetica', id_size) + 12)
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, status='FINAL', findings='Normal study',
        )
        text = build_radiology_report_pdf(report, letterhead=False).decode('latin-1', errors='ignore')
        self.assertIn('DIGITALIMAG0000000090', text)
        self.assertIn('CHIDERA', text)

    def test_short_findings_stay_with_the_signature(self):
        from io import BytesIO

        from pypdf import PdfReader

        from radiology.reports import build_radiology_report_pdf

        findings = (
            'The normal thoracic kyphosis is maintained. '
            'The vertebral heights and bone density appear normal. '
            'The disc spaces and bony alignments are intact. '
            'No paraspinal lesion seen. '
            'The prevertebral space is within normal limits. '
            'Conclusion: Normal findings.'
        )
        self.exam.status = 'ACQUIRED'
        self.exam.save(update_fields=['status'])
        report = RadiologyReport.objects.create(
            exam=self.exam, author=self.user, finalized_by=self.user, status='FINAL',
            findings=findings,
        )
        reader = PdfReader(BytesIO(build_radiology_report_pdf(report, letterhead=False)))
        pages = [page.extract_text() or '' for page in reader.pages]
        self.assertTrue(any('kyphosis' in text.lower() and 'Authenticated by' in text for text in pages))
