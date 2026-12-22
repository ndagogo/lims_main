from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase

from billing.models import Invoice, Payment
from core.models import Centre, UserCentreAccess
from patients.models import Patient, Visit
from referrals.models import ReferralDoctor, WithdrawalRequest

User = get_user_model()


def grant_marketer(user):
    role, _created = Group.objects.get_or_create(name='Marketer')
    role.permissions.set(Permission.objects.filter(codename__in=[
        'manage_referral_doctors',
        'view_commissionledgerentry',
        'view_daily_collections',
    ]))
    user.groups.add(role)


class MarketerRoleTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='Nowas')
        self.other = Centre.objects.create(code='IND', name='Independence')
        self.user = User.objects.create_user(
            username='marketer.ada', email='marketer.ada@example.test', password='A-long-unique-password-2026!',
            first_name='Ada', last_name='Marketer',
        )
        grant_marketer(self.user)
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, is_default=True,
        )
        self.screen = Client()
        self.screen.force_login(self.user)

    def test_marketer_onboards_doctors_without_the_rest_of_the_catalog(self):
        for path in ('/catalog/', '/catalog/tests/', '/catalog/centres/', '/enterprise/tariffs/', '/users/', '/roles/'):
            self.assertEqual(self.screen.get(path).status_code, 403, msg=path)
        page = self.screen.get('/catalog/doctors/')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Referral doctors')
        self.assertNotContains(page, 'CATALOG &amp; PRICING')
        self.assertNotContains(page, '>Delete<')
        home = self.screen.get('/')
        self.assertContains(home, 'Referral doctors')
        self.assertContains(home, 'Daily sales')
        self.assertNotContains(home, 'Open catalog')

        created = self.screen.post('/catalog/doctors/', {
            'action': 'create', 'centre': str(self.centre.pk),
            'title': 'Dr', 'first_name': 'Chinedu', 'last_name': 'Eze',
            'phone': '08031234567', 'account_number': '0123456789',
            'bank_name': 'GTBank', 'account_name': 'Chinedu Eze',
            'commission_type': 'PERCENT', 'commission_value': '10',
            'is_active': 'on', 'is_active_submitted': '1',
        })
        self.assertEqual(created.status_code, 302)
        doctor = ReferralDoctor.objects.get(first_name='Chinedu', last_name='Eze')
        self.assertEqual(doctor.phone, '08031234567')
        self.assertEqual(doctor.account_number, '0123456789')
        self.assertEqual(doctor.onboarded_by_id, self.user.pk)
        self.assertEqual(doctor.centre_id, self.centre.pk)

        blocked = self.screen.post('/catalog/doctors/', {
            'action': 'create', 'centre': str(self.other.pk),
            'first_name': 'Foreign', 'last_name': 'Doctor',
            'commission_type': 'PERCENT', 'commission_value': '0',
            'is_active_submitted': '1',
        }, follow=True)
        self.assertContains(blocked, 'Choose a centre you can work in.')
        self.assertFalse(ReferralDoctor.objects.filter(last_name='Doctor').exists())

        outsider = ReferralDoctor.objects.create(
            centre=self.other, doctor_code='INDXX00001', first_name='Hidden', last_name='Physician',
            commission_type='PERCENT', commission_value=Decimal('0'),
        )
        listing = self.screen.get('/catalog/doctors/')
        self.assertNotContains(listing, 'Hidden')
        self.assertEqual(self.screen.get(f'/catalog/doctors/?doctor={outsider.pk}').status_code, 200)
        self.assertNotContains(self.screen.get(f'/catalog/doctors/?doctor={outsider.pk}'), 'INDXX00001')
        removed = self.screen.post('/catalog/doctors/', {
            'action': 'delete', 'doctor': str(doctor.pk),
        }, follow=True)
        self.assertContains(removed, 'Only a platform administrator can delete')
        self.assertTrue(ReferralDoctor.objects.filter(pk=doctor.pk).exists())

    def test_marketer_views_referral_business_but_cannot_settle_or_open_accounts(self):
        doctor = ReferralDoctor.objects.create(
            centre=self.centre, doctor_code='NWSCE00001', first_name='Chinedu', last_name='Eze',
            commission_type='PERCENT', commission_value=Decimal('5'),
        )
        withdrawal = WithdrawalRequest.objects.create(doctor=doctor, amount=Decimal('1500.00'), requested_by=self.user)
        self.assertEqual(self.screen.get('/enterprise/referrals/').status_code, 200)
        self.assertEqual(self.screen.get('/enterprise/referrals/doctors/').status_code, 200)
        self.assertContains(self.screen.get('/enterprise/referrals/doctors/'), 'NWSCE00001')
        payouts = self.screen.get('/enterprise/referrals/payouts/')
        self.assertContains(payouts, 'You can view payouts')
        denied = self.screen.post('/enterprise/referrals/payouts/', {
            'action': 'approve', 'withdrawal': str(withdrawal.pk),
        }, follow=True)
        self.assertContains(denied, 'You cannot review or settle')
        withdrawal.refresh_from_db()
        self.assertEqual(withdrawal.status, 'REQUESTED')
        self.assertEqual(self.screen.get('/accounts/').status_code, 403)
        self.assertEqual(self.screen.get('/accounts/reports/').status_code, 403)
        self.assertEqual(self.screen.get('/accounts/refunds/').status_code, 403)

    def test_daily_sales_are_limited_to_her_centres(self):
        self._collect(self.centre, '8001111111', Decimal('1000.00'))
        self._collect(self.other, '8002222222', Decimal('2500.00'))
        page = self.screen.get('/sales/daily/?period=daily')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Daily sales')
        self.assertContains(page, '₦1,000')
        self.assertNotContains(page, '₦2,500')
        self.assertNotContains(page, '8002222222')
        stranger = User.objects.create_user(username='desk.only', email='desk.only@example.test', password='A-long-unique-password-2026!')
        stranger.groups.add(Group.objects.get_or_create(name='Front Desk')[0])
        screen = Client()
        screen.force_login(stranger)
        self.assertEqual(screen.get('/sales/daily/').status_code, 403)

    def _collect(self, centre, phone, amount):
        patient = Patient.objects.create(first_name='Pat', last_name=phone, phone_number=phone)
        visit = Visit.objects.create(patient=patient, centre=centre, registered_by=self.user)
        invoice = Invoice.objects.create(visit=visit, created_by=self.user, status='UNPAID')
        Payment.objects.create(invoice=invoice, amount=amount, method='CASH', received_by=self.user)
