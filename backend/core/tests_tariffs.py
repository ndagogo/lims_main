from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from core.models import Centre, UserCentreAccess
from laboratory.models import ServiceGroup, Tariff, Test, TestPrice
from radiology.models import ImagingPrice, ImagingProcedure

User = get_user_model()


class TariffEditorSearchTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user(
            username='tariff.admin',
            email='tariff.admin@example.test',
            password='A-long-unique-password-2026!',
        )
        self.admin.groups.add(Group.objects.get_or_create(name='Platform Administrator')[0])
        self.centre = Centre.objects.create(code='TRF', name='Tariff Centre')
        UserCentreAccess.objects.create(
            user=self.admin, centre=self.centre,
            can_view=True, can_register=True, can_edit=True, can_approve=True, is_default=True,
        )
        self.client.force_login(self.admin)
        self.tariff = Tariff.objects.create(name='Search Tariff')
        self.group = ServiceGroup.objects.create(name='Chemical Pathology', code='2')
        self.test = Test.objects.create(
            name='24HOURS URINE PROTEIN',
            service_group=self.group,
            department='CHEMICAL PATHOLOGY',
        )
        self.procedure = ImagingProcedure.objects.create(
            code='XRCHEST', name='Chest X-ray', modality_type='XRAY',
        )

    def test_editor_search_finds_tests_without_a_service_group(self):
        page = self.client.get(f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Search tests')
        self.assertContains(page, 'Search works without choosing a group or modality.')
        self.assertContains(page, 'Activity history')
        self.assertNotContains(page, '<th>Detail</th>')

        found = self.client.get(f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit&q=urine')
        self.assertContains(found, '24HOURS URINE PROTEIN')
        self.assertContains(found, self.test.code)
        self.assertContains(found, 'Chemical Pathology')
        self.assertNotContains(found, 'Chest X-ray')

        by_group = self.client.get(f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit&q=Chemical')
        self.assertContains(by_group, '24HOURS URINE PROTEIN')

        imaging = self.client.get(f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit&q=X-ray')
        self.assertContains(imaging, 'Chest X-ray')
        self.assertContains(imaging, 'XRCHEST')

        saved = self.client.post(
            f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit&q=urine',
            {
                'action': 'save_search_prices',
                'q': 'urine',
                'selected_tests': [str(self.test.pk)],
                f'price_{self.test.pk}': '4500',
                f'percentage_{self.test.pk}': '0',
                f'outsource_{self.test.pk}': '0',
            },
        )
        self.assertEqual(saved.status_code, 302)
        self.assertIn('q=urine', saved['Location'])
        price = TestPrice.objects.get(tariff=self.tariff, test=self.test)
        self.assertEqual(price.price, Decimal('4500'))

        imaging_saved = self.client.post(
            f'/enterprise/tariffs/{self.tariff.pk}/?mode=edit&q=Chest',
            {
                'action': 'save_search_prices',
                'q': 'Chest',
                'selected_procedures': [str(self.procedure.pk)],
                f'img_price_{self.procedure.pk}': '8000',
                f'img_percentage_{self.procedure.pk}': '0',
                f'img_outsource_{self.procedure.pk}': '0',
            },
        )
        self.assertEqual(imaging_saved.status_code, 302)
        self.assertEqual(
            ImagingPrice.objects.get(tariff=self.tariff, procedure=self.procedure).price,
            Decimal('8000'),
        )
