"""Part-paid bills reach the benches only when the registering centre allows it."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from rest_framework.test import APIClient

from billing.eligibility import check_visit_release
from billing.models import Invoice
from core.models import Centre, UserCentreAccess
from laboratory.models import SampleCodeConfig, ServiceGroup, Tariff, Test, TestPrice
from patients.models import Visit
from radiology.models import ImagingModality, ImagingPrice, ImagingProcedure

User = get_user_model()


class PartPaidProcessingTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='PPD', name='Part Paid Centre')
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='7', is_active=True)
        group = ServiceGroup.objects.create(name='Haematology', code='1')
        self.test = Test.objects.create(code='CBC-PP', name='Complete Blood Count', service_group=group)
        self.tariff = Tariff.objects.create(name='Standard PP')
        TestPrice.objects.create(tariff=self.tariff, test=self.test, price=Decimal('10000.00'))
        self.procedure = ImagingProcedure.objects.create(code='XR-PP', name='Chest X-ray', modality_type='XRAY')
        ImagingPrice.objects.create(tariff=self.tariff, procedure=self.procedure, price=Decimal('5000.00'))
        ImagingModality.objects.create(centre=self.centre, code='XRPP', name='X-ray', modality_type='XRAY')
        self.desk = self._person('desk.pp', 'Front Desk', can_register=True)
        self.cashier = self._person('cash.pp', 'Cashier')
        self.phleb = self._person('phleb.pp', 'Phlebotomist')
        self.radio = self._person('radio.pp', 'Radiographer')
        self.lab = self._person('lab.pp', 'Laboratory Scientist')

    def _person(self, username, role, *, can_register=True):
        user = User.objects.create_user(
            username=username, email=f'{username}@example.test', password='A-long-unique-password-2026!',
        )
        user.groups.add(Group.objects.get_or_create(name=role)[0])
        UserCentreAccess.objects.create(
            user=user, centre=self.centre, can_view=True, can_register=can_register,
            can_edit=True, can_approve=True, is_default=True,
        )
        screen = Client()
        screen.force_login(user)
        screen.user = user
        return screen

    def _register(self, first_name, phone):
        registered = self.desk.post('/patients/register/', {
            'action': 'register', 'centre': str(self.centre.pk),
            'first_name': first_name, 'last_name': 'Partial',
            'phone_number': phone,
            'referral_source': 'SELF', 'tariff': str(self.tariff.pk),
            'lab_tests': str(self.test.pk), 'imaging_tests': str(self.procedure.pk),
        })
        self.assertEqual(registered.status_code, 302)
        visit = Visit.objects.get(patient__first_name=first_name, patient__last_name='Partial')
        invoice = Invoice.objects.get(visit=visit)
        self.assertEqual(invoice.status, 'UNPAID')
        return visit, invoice

    def _part_pay(self, invoice):
        paid = self.cashier.post('/accounts/', {
            'action': 'pay', 'invoice': str(invoice.pk), 'amount': '4000.00', 'method': 'CASH',
        }, follow=True)
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, 'PART_PAID', paid.content.decode(errors='replace')[-400:])

    def test_part_paid_stays_off_the_benches_until_the_centre_allows_it(self):
        _visit, invoice = self._register('Ngozi', '8031110001')
        self._part_pay(invoice)
        self.assertNotContains(self.phleb.get('/phlebotomy/'), 'Ngozi')
        self.assertNotContains(self.radio.get('/radiology/'), 'Ngozi')
        blockers = check_visit_release(invoice.visit, check_workflow=False)
        self.assertTrue(any(blocker.code == 'unpaid_invoice' for blocker in blockers))

    def test_allowing_centre_opens_part_paid_work_and_keeps_started_work(self):
        self.centre.allow_part_paid_processing = True
        self.centre.save(update_fields=['allow_part_paid_processing'])
        visit, invoice = self._register('Ada', '8031110002')
        self._part_pay(invoice)
        self.assertContains(self.phleb.get('/phlebotomy/'), 'Ada')
        self.assertContains(self.radio.get('/radiology/'), 'Ada')
        order = visit.lab_orders.get()
        collected = APIClient()
        collected.force_authenticate(user=self.phleb.user)
        response = collected.post(f'/api/lab-orders/{order.pk}/collect/', {}, format='json')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertContains(self.lab.get('/laboratory/'), 'ADA')
        blockers = check_visit_release(visit, check_workflow=False)
        self.assertTrue(any(blocker.code == 'unpaid_invoice' for blocker in blockers))

        self.centre.allow_part_paid_processing = False
        self.centre.save(update_fields=['allow_part_paid_processing'])
        self.assertContains(self.lab.get('/laboratory/'), 'ADA')
        self.assertContains(self.phleb.get('/phlebotomy/', {'view': 'history'}), 'Ada')
        _later, later_invoice = self._register('Chidi', '8031110004')
        self._part_pay(later_invoice)
        self.assertNotContains(self.phleb.get('/phlebotomy/'), 'Chidi')
        self.assertNotContains(self.radio.get('/radiology/'), 'Chidi')

        imaging = visit.imaging_orders.get()
        imaging.status = 'IN_PROGRESS'
        imaging.save(update_fields=['status', 'updated_at'])
        exam = imaging.exam
        exam.status = 'IN_PROGRESS'
        exam.started_at = exam.updated_at
        exam.save(update_fields=['status', 'started_at', 'updated_at'])
        self.assertContains(self.radio.get('/radiology/'), 'Ada')

    def test_collection_is_refused_when_the_centre_requires_full_payment(self):
        visit, invoice = self._register('Bola', '8031110003')
        self._part_pay(invoice)
        order = visit.lab_orders.get()
        collected = APIClient()
        collected.force_authenticate(user=self.phleb.user)
        response = collected.post(f'/api/lab-orders/{order.pk}/collect/', {}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertIn('paid invoice', response.content.decode().lower())

    def test_centre_admin_sets_the_switch_and_a_cashier_cannot(self):
        admin = self._person('admin.pp', 'Centre Administrator')
        page = admin.get('/centres/payment-policy/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Allow processing of part-paid bills')
        self.assertContains(page, 'PPD')
        saved = admin.post('/centres/payment-policy/', {
            'centre': str(self.centre.pk),
            'allow_part_paid_processing': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        self.centre.refresh_from_db()
        self.assertTrue(self.centre.allow_part_paid_processing)
        self.assertEqual(self.cashier.get('/centres/payment-policy/').status_code, 403)
        self.assertNotContains(self.cashier.get('/'), 'Part-paid processing')

    def test_platform_centre_form_saves_the_switch(self):
        platform = User.objects.create_superuser(
            username='platform.pp', email='platform.pp@example.test', password='A-long-unique-password-2026!',
        )
        screen = Client()
        screen.force_login(platform)
        page = screen.get(f'/catalog/centres/?centre={self.centre.pk}')
        self.assertContains(page, 'name="allow_part_paid_processing"')
        saved = screen.post('/catalog/centres/', {
            'action': 'update',
            'centre': str(self.centre.pk),
            'code': self.centre.code,
            'name': self.centre.name,
            'timezone': 'Africa/Lagos',
            'is_active': 'on',
            'show_centre_name_submitted': '1',
            'show_centre_name_on_receipt': 'on',
            'allow_part_paid_processing': 'on',
            'require_patient_form': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        self.centre.refresh_from_db()
        self.assertTrue(self.centre.allow_part_paid_processing)
