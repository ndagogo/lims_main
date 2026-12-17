"""Same-user lifecycle, signature gate, and partial visit release."""
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.test import APIClient

from billing.eligibility import assert_lab_result_releasable, sibling_workflow_release_blockers
from billing.models import Invoice, InvoiceItem, Payment
from core.models import Centre, UserCentreAccess
from patients.models import Patient, PatientDocument, Visit
from workflows.models import OrderWorkflowInstance, WorkflowDefinition, WorkflowStep
from .models import LabOrder, LabResult, Sample, SampleCodeConfig, ServiceGroup, Tariff, Test
from .sod import assert_authenticator_has_signature, assert_not_same_person

User = get_user_model()


def _signature_is_above_name(pdf_bytes, name):
    """The signature image bottom sits above the authenticating name."""
    import re

    from pypdf import PdfReader

    raw = PdfReader(BytesIO(pdf_bytes)).pages[0].get_contents().get_data().decode('latin-1', 'replace')
    name_at = raw.find(f'({name})')
    image_at = raw.rfind(' Do', 0, name_at)
    if name_at < 0 or image_at < 0:
        return False
    image_y = _image_bottom(raw[max(0, image_at - 220):image_at])
    name_y = _text_baseline(raw[max(0, name_at - 280):name_at])
    return image_y is not None and name_y is not None and image_y > name_y


def _image_bottom(block):
    import re
    placed = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) cm', block)
    scaled = re.findall(r'[-\d.]+ 0 0 [-\d.]+ ([-\d.]+) ([-\d.]+) cm', block)
    if scaled and float(scaled[-1][1]):
        return float(scaled[-1][1])
    if placed:
        return float(placed[-1][1])
    return None


def _text_baseline(block):
    import re
    placed = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) cm', block)
    local = re.findall(r'1 0 0 1 ([-\d.]+) ([-\d.]+) Tm', block)
    if local and (float(local[-1][1]) > 20 or not placed):
        return float(local[-1][1])
    if placed and local:
        return float(placed[-1][1]) + float(local[-1][1])
    if placed:
        return float(placed[-1][1])
    return None


def _tiny_png():
    from PIL import Image

    raw = BytesIO()
    Image.new('RGB', (120, 40), (20, 20, 20)).save(raw, 'PNG')
    return SimpleUploadedFile('sig.png', raw.getvalue(), content_type='image/png')


class LabSodAndPartialReleaseTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='lab.manager', email='lm@example.test',
            password='Strong-test-password-2026!',
        )
        for role in ('Laboratory Scientist', 'Lab Manager'):
            self.user.groups.add(Group.objects.get_or_create(name=role)[0])
        self.centre = Centre.objects.create(code='SOD', name='SoD Centre')
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
        )
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='4')
        patient = Patient.objects.create(first_name='SoD', last_name='Case', phone_number='08012121212')
        self.visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.user)
        PatientDocument.objects.create(
            visit=self.visit, document_type='REGISTRATION', uploaded_by=self.user,
            file=SimpleUploadedFile('reg.pdf', b'%PDF-1.4', content_type='application/pdf'),
        )
        group = ServiceGroup.objects.create(name='Haem', code='1')
        tariff = Tariff.objects.create(name='Standard')
        self.orders = []
        self.samples = []
        self.results = []
        for code, name, status in (
            ('CBC', 'Complete Blood Count', 'AUTHENTICATED'),
            ('ESR', 'Erythrocyte Sedimentation Rate', 'AUTHENTICATED'),
        ):
            test = Test.objects.create(
                code=code, name=name, department='PATHOLOGY', department_code='1',
                service_group=group, specimen='EDTA',
            )
            order = LabOrder.objects.create(visit=self.visit, test=test, tariff=tariff, price='5000')
            invoice = Invoice.objects.create(visit=self.visit, created_by=self.user, status='UNPAID')
            InvoiceItem.objects.create(
                invoice=invoice, lab_order=order, test=test, tariff=tariff, unit_price=Decimal('5000'),
            )
            Payment.objects.create(invoice=invoice, amount=Decimal('5000'), method='CASH', received_by=self.user)
            sample = Sample.objects.create(
                order=order, centre=self.centre, status=status, collected_by=self.user,
            )
            result = LabResult.objects.create(
                sample=sample, status=status, entered_by=self.user,
                reviewed_by=self.user, authenticated_by=self.user,
            )
            self.orders.append(order)
            self.samples.append(sample)
            self.results.append(result)

        wf = WorkflowDefinition.objects.create(
            code='SOD_WF', name='SoD WF', version=1, status='PUBLISHED', is_active=True,
        )
        auth_step = WorkflowStep.objects.create(
            workflow=wf, code='AUTHENTICATED', name='Authenticate', sort_order=10,
        )
        proc_step = WorkflowStep.objects.create(
            workflow=wf, code='PROCESSING', name='Sample processing', sort_order=5,
            sample_status='PROCESSING',
        )
        OrderWorkflowInstance.objects.create(
            lab_order=self.orders[0], workflow=wf, current_step=auth_step, bound_version=1,
        )
        OrderWorkflowInstance.objects.create(
            lab_order=self.orders[1], workflow=wf, current_step=proc_step, bound_version=1,
        )

    def test_same_user_blocked_until_centre_flag(self):
        with self.assertRaises(PermissionDenied):
            assert_not_same_person(
                user=self.user, other_user_id=self.user.id, centre=self.centre,
                message='blocked',
            )
        self.centre.allow_same_user_result_lifecycle = True
        self.centre.save(update_fields=['allow_same_user_result_lifecycle'])
        assert_not_same_person(
            user=self.user, other_user_id=self.user.id, centre=self.centre,
            message='blocked',
        )

    def test_signature_required(self):
        with self.assertRaises(ValidationError):
            assert_authenticator_has_signature(self.user)
        self.user.signature = _tiny_png()
        self.user.save()
        assert_authenticator_has_signature(self.user)

    def test_authenticated_pdf_embeds_authenticator_signature(self):
        from laboratory.reports import build_result_pdf
        from laboratory.templates_svc import freeze_result_configuration

        self.user.signature = _tiny_png()
        self.user.job_title = 'Lab Manager'
        self.user.save()
        result = self.results[0]
        freeze_result_configuration(result, signer=self.user)
        result.refresh_from_db()
        auth = result.configuration_snapshot['authenticator']
        self.assertTrue(auth['has_signature'])
        self.assertTrue(auth['signature_path'])
        pdf = build_result_pdf(result, letterhead=False)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertIn(b'/Image', pdf)
        self.assertTrue(_signature_is_above_name(pdf, auth['name']))

    def test_pdf_uses_live_signature_when_snapshot_path_empty(self):
        """Older authentications froze name only; PDF must still print the live mark."""
        from laboratory.reports import build_result_pdf

        self.user.signature = _tiny_png()
        self.user.save()
        result = self.results[0]
        result.configuration_snapshot = {
            'format': {'show_authenticator_signature': True, 'signature_label': 'Authenticated by'},
            'authenticator': {
                'name': str(self.user),
                'title': 'Lab Manager',
                'signature_path': '',
                'has_signature': False,
            },
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        pdf = build_result_pdf(result, letterhead=False)
        self.assertIn(b'/Image', pdf)

    def test_partial_release_requires_confirm(self):
        ready = self.results[0]
        blockers = sibling_workflow_release_blockers(ready)
        self.assertTrue(any('ESR' in row for row in blockers))
        with self.assertRaises(ValidationError):
            assert_lab_result_releasable(ready, confirm_partial=False)
        assert_lab_result_releasable(ready, confirm_partial=True)

    def test_release_desk_shows_confirm_message(self):
        screen = Client()
        screen.force_login(self.user)
        page = screen.get('/laboratory/?stage=release')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Sample processing')
        self.assertContains(page, 'labConfirmPartialRelease')
        self.assertContains(page, 'confirm_partial_release')
