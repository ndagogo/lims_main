"""Centre receipt phones/footer, price-display defaults OFF, POS/TRANSFER bank tagging."""
from decimal import Decimal
from io import BytesIO

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader
from rest_framework.test import APIClient

from billing.models import Invoice, Payment
from billing.pricing import effective_show_test_prices
from billing.receipt_pdf import build_receipt_pdf
from core.models import Centre, CentreBank, CentrePhone, UserCentreAccess
from patients.models import Patient, RegistrationChannel, Visit


User = get_user_model()


def _pdf_text(payload):
    reader = PdfReader(BytesIO(payload))
    return '\n'.join(page.extract_text() or '' for page in reader.pages)


class CentreReceiptAndBankTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='TST', name='Test Centre', phone='0800111222')
        self.user = User.objects.create_user(
            username='cashier', email='cashier@example.test', password='A-long-unique-password-2026!',
        )
        self.user.groups.add(Group.objects.get_or_create(name='Accounts')[0])
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, can_register=True, can_edit=True, is_default=True,
        )
        self.patient = Patient.objects.create(first_name='Ada', last_name='Okeke', phone_number='0800111222')
        self.visit = Visit.objects.create(
            patient=self.patient, centre=self.centre, referral_source='SELF', show_test_prices=False,
            registered_by=self.user,
        )
        self.invoice = Invoice.objects.create(
            visit=self.visit, payer_name='Ada', subtotal=Decimal('1000.00'), total=Decimal('1000.00'),
            status='UNPAID', created_by=self.user,
        )
        self.bank = CentreBank.objects.create(
            centre=self.centre, bank_name='Access Bank', account_name='HFDN TST', account_number='0123456789',
        )
        self.api = APIClient()
        self.api.force_authenticate(self.user)

    def test_receipt_uses_selected_phones_and_footer(self):
        CentrePhone.objects.create(
            centre=self.centre, label='Lab', number='0800111000', show_on_receipt=True, sort_order=0,
        )
        CentrePhone.objects.create(
            centre=self.centre, label='Private', number='0800999000', show_on_receipt=False, sort_order=1,
        )
        self.centre.receipt_footer = 'NO REFUND after payment. Thanks Management'
        self.centre.save(update_fields=['receipt_footer'])
        phones = self.centre.receipt_phone_numbers()
        self.assertEqual(phones, ['Lab: 0800111000'])
        contact = self.centre.receipt_contact_line()
        self.assertIn('0800111000', contact)
        self.assertNotIn('0800999000', contact)
        payment = Payment.objects.create(
            invoice=self.invoice, amount=Decimal('1000.00'), method='CASH', received_by=self.user,
        )
        self.assertEqual(payment.invoice.visit.centre.receipt_footer, 'NO REFUND after payment. Thanks Management')
        pdf = build_receipt_pdf(payment)
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertGreater(len(pdf), 500)

    def test_centre_name_can_be_hidden_on_receipt(self):
        from billing.receipt_layout import get_receipt_format, receipt_branding_context

        self.centre.show_centre_name_on_receipt = False
        self.centre.save(update_fields=['show_centre_name_on_receipt'])
        fmt = get_receipt_format(self.centre)
        branding = receipt_branding_context(self.centre, fmt=fmt, org_legal_name='Health Focus Diagnostics')
        keys = [block['key'] for block in branding['blocks']]
        self.assertNotIn('centre_name', keys)
        self.assertIn('org_name', keys)
        payment = Payment.objects.create(
            invoice=self.invoice, amount=Decimal('1000.00'), method='CASH', received_by=self.user,
        )
        pdf = build_receipt_pdf(payment)
        self.assertTrue(pdf.startswith(b'%PDF'))

    def test_thermal_receipt_layout_order_and_paper(self):
        from billing.receipt_layout import get_receipt_format, paper_page_size_points, receipt_branding_context
        from reportlab.lib.units import mm

        fmt = get_receipt_format(self.centre)
        fmt.paper_width = 'THERMAL_58'
        fmt.header_order = ['centre_name', 'logo', 'org_name', 'address', 'contact']
        fmt.show_org_name = False
        fmt.show_contact = False
        fmt.show_address = False
        fmt.show_logo = False
        fmt.save()
        self.centre.show_centre_name_on_receipt = True
        self.centre.address = ''
        self.centre.save(update_fields=['show_centre_name_on_receipt', 'address'])
        branding = receipt_branding_context(self.centre, fmt=fmt, org_legal_name='Org Legal')
        self.assertEqual(branding['paper_width_mm'], 58)
        self.assertTrue(branding['is_thermal'])
        self.assertEqual([b['key'] for b in branding['blocks']], ['centre_name'])
        width, _height = paper_page_size_points(fmt)
        self.assertAlmostEqual(width, 58 * mm, places=2)
        payment = Payment.objects.create(
            invoice=self.invoice, amount=Decimal('1000.00'), method='CASH', received_by=self.user,
        )
        pdf = build_receipt_pdf(payment)
        self.assertTrue(pdf.startswith(b'%PDF'))

    def test_price_display_defaults_off_when_channel_missing_or_off(self):
        self.assertFalse(effective_show_test_prices(centre=self.centre, channel_code='SELF'))
        RegistrationChannel.objects.create(
            centre=self.centre, code='SELF', name='Self', show_test_prices=False, is_active=True,
        )
        self.assertFalse(effective_show_test_prices(centre=self.centre, channel_code='SELF'))

    def test_pos_payment_requires_centre_bank(self):
        bad = self.api.post('/api/payments/', {
            'invoice': str(self.invoice.pk),
            'amount': '1000.00',
            'method': 'POS',
            'reference': 'slip-1',
        }, format='json')
        self.assertEqual(bad.status_code, 400)

        ok = self.api.post('/api/payments/', {
            'invoice': str(self.invoice.pk),
            'amount': '1000.00',
            'method': 'POS',
            'reference': 'slip-1',
            'centre_bank': str(self.bank.pk),
        }, format='json')
        self.assertEqual(ok.status_code, 201, ok.content)
        payment = Payment.objects.get(pk=ok.data['id'])
        self.assertEqual(payment.centre_bank_id, self.bank.pk)

    def test_referral_doctor_name_follows_receipt_toggle(self):
        from billing.receipt_layout import get_receipt_format, receipt_referring_doctor_name
        from referrals.defaults import ensure_default_doctor
        from referrals.models import ReferralAttribution, ReferralDoctor

        doctor = ReferralDoctor.objects.create(
            centre=self.centre, doctor_code='TST-DR0001', title='Dr',
            first_name='Chinedu', last_name='Eze',
            commission_type='PERCENT', commission_value=Decimal('0'),
        )
        ReferralAttribution.objects.create(visit=self.visit, doctor=doctor, recorded_by=self.user)
        fmt = get_receipt_format(self.centre)
        self.assertFalse(fmt.show_referral_doctor)
        self.assertEqual(receipt_referring_doctor_name(self.visit, fmt=fmt), '')

        payment = Payment.objects.create(
            invoice=self.invoice, amount=Decimal('1000.00'), method='CASH', received_by=self.user,
        )
        hidden = _pdf_text(build_receipt_pdf(payment))
        self.assertNotIn('Chinedu', hidden)

        fmt.show_referral_doctor = True
        fmt.save(update_fields=['show_referral_doctor', 'updated_at'])
        self.assertEqual(receipt_referring_doctor_name(self.visit, fmt=fmt), 'Dr Chinedu Eze')
        shown = _pdf_text(build_receipt_pdf(payment))
        self.assertIn('Referred by', shown)
        self.assertIn('Dr Chinedu Eze', shown)
        self.assertLess(shown.find('0800111222'), shown.find('Referred by'))

        self.client.force_login(self.user)
        page = self.client.get(reverse('payment-receipt', args=[payment.pk]))
        html = page.content.decode()
        self.assertLess(html.find('0800111222'), html.find('<strong>Referred by</strong>'))
        self.assertIn('Dr Chinedu Eze', html)

        attribution = self.visit.referral_attribution
        attribution.doctor = ensure_default_doctor(self.centre)
        attribution.save()
        self.visit.referral_attribution = attribution
        self.assertEqual(receipt_referring_doctor_name(self.visit, fmt=fmt), '')
        blank = _pdf_text(build_receipt_pdf(payment))
        self.assertNotIn('DEFAULT', blank)
        self.assertNotIn('Chinedu', blank)

    def test_receipt_customisation_saves_referral_doctor_toggle(self):
        from billing.receipt_layout import get_receipt_format

        self.user.is_superuser = True
        self.user.save(update_fields=['is_superuser'])
        self.client.force_login(self.user)
        page = self.client.get(f'/catalog/centres/?centre={self.centre.pk}')
        self.assertContains(page, 'name="show_referral_doctor"')
        self.assertContains(page, 'Display referral doctor')
        saved = self.client.post('/catalog/centres/', {
            'action': 'save_receipt_format',
            'centre': str(self.centre.pk),
            'paper_width': 'THERMAL_80',
            'body_font_size': '11',
            'margin_mm': '4',
            'receipt_visibility_submitted': '1',
            'show_referral_doctor': 'on',
            'show_centre_name_on_receipt': 'on',
            'compact_mode': 'on',
            'header_order': ['logo', 'org_name', 'centre_name', 'address', 'contact'],
        })
        self.assertEqual(saved.status_code, 302, saved.content)
        fmt = get_receipt_format(self.centre)
        fmt.refresh_from_db()
        self.assertTrue(fmt.show_referral_doctor)
        preview = self.client.get(f'/catalog/receipt-preview/?centre={self.centre.pk}')
        preview_html = preview.content.decode()
        self.assertLess(preview_html.find('08031234567'), preview_html.find('<strong>Referred by</strong>'))
        self.assertIn('Dr Chinedu Eze', preview_html)
        self.assertContains(preview, 'Referral doctor')

    def test_centre_patient_form_upload_toggle(self):
        self.user.is_superuser = True
        self.user.save(update_fields=['is_superuser'])
        self.client.force_login(self.user)
        page = self.client.get(f'/catalog/centres/?centre={self.centre.pk}')
        self.assertContains(page, 'name="require_patient_form"')
        self.assertContains(page, 'Patient form upload required')
        self.assertContains(page, 'name="allow_same_user_radiology_approval"')
        self.assertContains(page, 'Allow same user to approve radiology results')
        self.assertTrue(self.centre.require_patient_form)
        saved = self.client.post('/catalog/centres/', {
            'action': 'update',
            'centre': str(self.centre.pk),
            'code': self.centre.code,
            'name': self.centre.name,
            'timezone': 'Africa/Lagos',
            'is_active': 'on',
            'show_centre_name_submitted': '1',
            'show_centre_name_on_receipt': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        self.centre.refresh_from_db()
        self.assertFalse(self.centre.require_patient_form)
        self.assertFalse(self.centre.allow_same_user_radiology_approval)
        restored = self.client.post('/catalog/centres/', {
            'action': 'update',
            'centre': str(self.centre.pk),
            'code': self.centre.code,
            'name': self.centre.name,
            'timezone': 'Africa/Lagos',
            'is_active': 'on',
            'show_centre_name_submitted': '1',
            'show_centre_name_on_receipt': 'on',
            'require_patient_form': 'on',
            'allow_same_user_radiology_approval': 'on',
        })
        self.assertEqual(restored.status_code, 302)
        self.centre.refresh_from_db()
        self.assertTrue(self.centre.require_patient_form)
        self.assertTrue(self.centre.allow_same_user_radiology_approval)
