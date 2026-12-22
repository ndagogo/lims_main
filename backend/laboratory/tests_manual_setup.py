"""Manual catalogue screens for help values, bands, kit groups, and microbiology."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase

from core.models import Centre, UserCentreAccess
from laboratory.models import (
    Antibiotic, Organism, ParameterGroup, ParameterHelpValue, ReferenceBand, ServiceGroup, Test, TestParameter,
)


class ManualCatalogueSetupTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='MAN', name='Manual Centre')
        User = get_user_model()
        self.admin = User.objects.create_user('manual.admin', email='manual.admin@example.test', password='x')
        self.admin.groups.add(Group.objects.get_or_create(name='Platform Administrator')[0])
        UserCentreAccess.objects.create(user=self.admin, centre=self.centre, can_view=True, is_default=True)
        self.client = Client()
        self.client.force_login(self.admin)
        group = ServiceGroup.objects.create(name='Manual group', code='2')
        self.test = Test.objects.create(name='Manual HIV', service_group=group)
        self.parameter = TestParameter.objects.create(code='MANHIV', name='HIV screen', result_type='QUALITATIVE')

    def test_parameter_page_saves_help_value_and_band(self):
        page = self.client.get(f'/catalog/parameters/?parameter={self.parameter.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Help values')
        self.assertContains(page, 'Reference bands')
        saved = self.client.post('/catalog/parameters/', {
            'action': 'save_help', 'parameter': self.parameter.pk,
            'help_code': 'NR', 'help_text': 'Non-Reactive', 'help_order': '1', 'help_expected': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        row = ParameterHelpValue.objects.get(parameter=self.parameter, code='NR')
        self.assertTrue(row.is_expected)
        band = self.client.post('/catalog/parameters/', {
            'action': 'save_band', 'parameter': self.parameter.pk,
            'band_label': 'G1', 'band_low': '90', 'band_text': 'Normal or high', 'band_flag': 'NORMAL', 'band_order': '1',
        })
        self.assertEqual(band.status_code, 302)
        self.assertTrue(ReferenceBand.objects.filter(parameter=self.parameter, label='G1').exists())

    def test_parameter_page_saves_a_kit_group(self):
        page = self.client.get(f'/catalog/parameters/?test={self.test.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Kit groups')
        formats = self.client.get(f'/catalog/formats/?test={self.test.pk}')
        self.assertNotContains(formats, 'Kit groups')
        self.assertNotContains(formats, 'Report profile')
        saved = self.client.post('/catalog/parameters/', {
            'action': 'save_kit_group', 'test': self.test.pk, 'group_name': 'HIV kit', 'group_code': 'KIT', 'group_order': '1',
        })
        self.assertEqual(saved.status_code, 302)
        group = ParameterGroup.objects.get(test=self.test, code='KIT')
        field = self.client.post('/catalog/parameters/', {
            'action': 'save_kit_field', 'group': group.pk, 'field_name': 'Result', 'field_code': 'RESULT',
            'field_choices': 'Reactive, Non-Reactive', 'field_order': '1',
        })
        self.assertEqual(field.status_code, 302)
        self.assertEqual(group.fields.get().choices, ['Reactive', 'Non-Reactive'])

    def test_microbiology_page_saves_an_organism_and_a_drug(self):
        page = self.client.get('/catalog/microbiology/')
        self.assertEqual(page.status_code, 200)
        self.client.post('/catalog/microbiology/', {'action': 'save_organism', 'code': 'EC', 'name': 'E. coli'})
        self.client.post('/catalog/microbiology/', {'action': 'save_antibiotic', 'code': 'CIP', 'name': 'Ciprofloxacin'})
        self.assertTrue(Organism.objects.filter(code='EC').exists())
        self.assertTrue(Antibiotic.objects.filter(code='CIP').exists())
