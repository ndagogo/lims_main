from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from core.models import Centre
from laboratory.models import (
    LabOrder, LabResult, ParameterGender, ReferenceRange, ResultTemplate, ResultValue,
    Sample, SampleCodeConfig, ServiceGroup, Tariff, Test, TestParameter, UnitOfMeasure,
)
from patients.models import Patient, Visit
from laboratory.parameter_codes import allocate_parameter_code

User = get_user_model()


class ParameterAndFormatSetupTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='param.admin', email='param.admin@example.test', password='A-long-unique-password-2026!',
        )
        self.centre = Centre.objects.create(code='PRM', name='Parameter Centre')
        group = ServiceGroup.objects.create(name='Haematology', code='1')
        self.test = Test.objects.create(name='Complete Blood Count', service_group=group, department='PATHOLOGY')
        self.client.force_login(self.admin)

    def test_units_are_seeded_and_parameter_code_uses_the_test_name(self):
        self.assertTrue(UnitOfMeasure.objects.filter(symbol='g/dL').exists())
        code = allocate_parameter_code(self.test, when=timezone.datetime(2026, 11, 25).date())
        self.assertTrue(code.startswith('LPCO251126'))

    def test_parameter_page_creates_a_code_and_format_maps_the_test(self):
        unit = UnitOfMeasure.objects.get(symbol='g/dL')
        self.assertEqual(self.client.get('/catalog/formats/').status_code, 200)
        page = self.client.get('/catalog/parameters/')
        self.assertContains(page, 'Test parameters')
        self.assertContains(page, 'g/dL')
        self.assertNotContains(page, 'Also place on a test format')
        self.assertNotContains(page, 'id="test-search"')
        saved = self.client.post('/catalog/parameters/', {
            'action': 'save_parameter',
            'param_name': 'Haemoglobin',
            'result_type': 'NUMBER',
            'unit_of_measure': unit.pk,
            'decimal_places': '1',
            'display_order': '1',
            'text_size': 'SAME',
            'result_position': 'BENEATH',
            'is_required': 'on',
            'show_in_report': 'on',
            'low': '12',
            'high': '16',
        })
        self.assertEqual(saved.status_code, 302)
        param = TestParameter.objects.get(name='Haemoglobin')
        self.assertIsNone(param.test_id)
        self.assertTrue(param.code.startswith('LPHA'))
        self.assertFalse(self.test.default_template.fields.filter(parameter=param).exists())
        self.assertEqual(param.unit, 'g/dL')
        tests_page = self.client.get(f'/catalog/tests/?test={self.test.pk}')
        self.assertNotContains(tests_page, 'Parameters (structured result fields)')
        self.assertContains(tests_page, 'Test parameters')
        found = self.client.get('/catalog/parameters/?q=Haemoglobin')
        self.assertContains(found, 'Haemoglobin')
        self.assertContains(found, param.code)
        self.assertNotContains(found, 'No parameters match that search.')
        missed = self.client.get('/catalog/parameters/?q=ZZZ-not-a-test')
        self.assertContains(missed, 'No parameters match that search.')

        fmt = self.client.post('/catalog/formats/', {
            'action': 'save_format',
            'test': self.test.pk,
            'report_title': 'Complete blood count',
            'column_caption_1': 'Test',
            'column_caption_2': 'Result',
            'column_caption_3': 'Units',
            'column_caption_4': 'Biological Reference Interval',
            'add_parameter': param.pk,
            'add_sequence': '1',
            'is_default_male': 'on',
            'is_default_female': 'on',
        })
        self.assertEqual(fmt.status_code, 302)
        self.test.refresh_from_db()
        self.assertIsNotNone(self.test.default_template_id)
        template = ResultTemplate.objects.get(pk=self.test.default_template_id)
        self.assertTrue(template.format_code.startswith('FMT'))
        self.assertEqual(template.fields.get().parameter_id, param.pk)
        desk = self.client.get(f'/catalog/formats/?test={self.test.pk}')
        self.assertContains(desk, template.format_code)
        self.assertContains(desk, 'Haemoglobin')
        self.assertContains(desk, 'id="format-test-search"')
        self.assertContains(desk, 'Search test name or code')
        self.assertContains(desk, 'id="format-parameter-search"')
        self.assertContains(desk, 'Search parameters to add')
        extra_a = TestParameter.objects.create(code='WBC', name='White cells', unit='10^9/L')
        extra_b = TestParameter.objects.create(code='PLT', name='Platelets', unit='10^9/L')
        both = self.client.post('/catalog/formats/', {
            'action': 'save_format',
            'test': self.test.pk,
            'format': template.pk,
            'report_title': 'Complete blood count',
            'new_parameter': [str(extra_a.pk), str(extra_b.pk)],
            f'new_sequence-{extra_a.pk}': '2',
            f'new_sequence-{extra_b.pk}': '3',
            f'new_subtitle-{extra_a.pk}': 'Count',
        })
        self.assertEqual(both.status_code, 302)
        self.assertEqual(
            set(template.fields.values_list('parameter__code', flat=True)),
            {param.code, 'WBC', 'PLT'},
        )
        self.assertEqual(template.fields.get(parameter=extra_a).section_label, 'Count')

    def test_normal_ranges_grid_and_gender_master(self):
        unit = UnitOfMeasure.objects.get(symbol='ng/mL') if UnitOfMeasure.objects.filter(symbol='ng/mL').exists() else UnitOfMeasure.objects.create(
            code='NGML', name='Nanograms per millilitre', symbol='ng/mL', is_active=True,
        )
        gender = ParameterGender.objects.get(code='FEMALE')
        page = self.client.get('/catalog/parameters/')
        self.assertContains(page, 'Normal Ranges')
        self.assertContains(page, 'Genders')
        self.assertContains(page, 'Abnormal Operator')
        self.assertContains(page, 'Critical Operator')
        self.assertContains(page, 'Critical Value')
        self.assertContains(page, 'A.V MIN')
        self.assertContains(page, 'Ver_Min')
        self.assertContains(page, 'Min_Min')
        self.assertContains(page, 'App_Flags')
        created = self.client.post('/catalog/parameters/', {
            'action': 'save_parameter',
            'test': self.test.pk,
            'param_name': 'Prolactin',
            'result_type': 'NUMBER',
            'unit_of_measure': unit.pk,
            'text_size': 'SAME',
            'result_position': 'BESIDE',
            'uses_normal_ranges': 'on',
            'show_in_report': 'on',
            'is_required': 'on',
            'range_id': [''],
            'range_gender': [str(gender.pk)],
            'range_age_min': ['0'],
            'range_age_max': ['1500'],
            'range_age_min_unit': ['MONTHS'],
            'range_age_max_unit': ['MONTHS'],
            'range_operator': ['<='],
            'range_low': ['3.46'],
            'range_high': ['19.40'],
            'range_display': ['<p><b>Premenopausal:</b> 3.34 - 26.72 ng/ml</p><p>Postmenopausal: 2.74 - 19.64 ng/ml</p>'],
            'range_abnormal_operator': ['>'],
            'range_critical_operator': ['>='],
            'range_approval_operator': [''],
            'range_critical_low': ['1'],
            'range_critical_high': ['50'],
            'range_critical_value': ['>= 50'],
            'range_approval_low': ['2'],
            'range_approval_high': ['40'],
            'range_approval_value': ['2 - 40'],
            'range_verify_low': ['1.5'],
            'range_verify_high': ['45'],
            'range_verify_range': ['1.5 - 45'],
            'range_pan_low': ['0'],
            'range_pan_high': ['100'],
            'range_pan_range': ['0 - 100'],
            'range_app_low': ['2'],
            'range_app_high': ['40'],
            'range_app_flags': ['H'],
            'range_unit': ['ng/mL'],
            'range_population': ['Adult female'],
        })
        self.assertEqual(created.status_code, 302, created.content)
        param = TestParameter.objects.get(name='Prolactin')
        self.assertTrue(param.uses_normal_ranges)
        row = ReferenceRange.objects.get(parameter=param, is_active=True)
        self.assertEqual(row.gender_id, gender.pk)
        self.assertEqual(row.sex, 'F')
        self.assertEqual(row.operator, '<=')
        self.assertEqual(row.abnormal_operator, '>')
        self.assertEqual(row.critical_operator, '>=')
        self.assertEqual(row.critical_value_text, '>= 50')
        self.assertEqual(str(row.approval_low), '2.0000')
        self.assertEqual(row.verify_range_text, '1.5 - 45')
        self.assertEqual(row.pan_range_text, '0 - 100')
        self.assertEqual(row.app_flags, 'H')
        self.assertEqual(row.unit, 'ng/mL')
        self.assertIn('<b>Premenopausal:</b>', row.display_text)
        self.assertIn('Premenopausal', row.display_text)
        from laboratory.services import plain_range_text
        self.assertIn('Premenopausal', plain_range_text(row.display_text))
        self.assertIsNotNone(row.age_min_years)
        page = self.client.get(f'/catalog/parameters/?parameter={param.pk}')
        self.assertContains(page, 'Premenopausal')
        self.assertContains(page, 'contenteditable="true"')
        self.assertContains(page, 'data-cmd="bold"')
        self.assertContains(page, 'function showDialog')
        self.assertNotContains(page, 'bootstrap.Modal')

    def test_used_parameter_is_removed_from_the_test_and_kept_on_the_result(self):
        param = TestParameter.objects.create(test=self.test, code='ALT', name='ALT', unit='IU/L')
        patient = Patient.objects.create(first_name='Kathy', last_name='Ibiam', phone_number='08020001111')
        visit = Visit.objects.create(patient=patient, centre=self.centre, registered_by=self.admin)
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='4')
        tariff = Tariff.objects.create(name='Main')
        order = LabOrder.objects.create(visit=visit, test=self.test, tariff=tariff, price='1000')
        sample = Sample.objects.create(order=order, centre=self.centre, status='RESULTED', specimen_type='Serum')
        result = LabResult.objects.create(sample=sample, status='RELEASED', entered_by=self.admin)
        ResultValue.objects.create(result=result, parameter=param, value='50', flag='HIGH')
        removed = self.client.post('/catalog/parameters/', {
            'action': 'delete_parameter',
            'parameter': param.pk,
        })
        self.assertEqual(removed.status_code, 302)
        param.refresh_from_db()
        self.assertFalse(param.is_active)
        self.assertFalse(param.show_in_report)
        value = ResultValue.objects.get(result=result, parameter=param)
        self.assertEqual(value.value, '50')
        page = self.client.get(f'/catalog/parameters/?test={self.test.pk}')
        self.assertNotContains(page, '>ALT<')
        unused = TestParameter.objects.create(test=self.test, code='AST', name='AST', unit='IU/L')
        gone = self.client.post('/catalog/parameters/', {
            'action': 'delete_parameter',
            'parameter': unused.pk,
        })
        self.assertEqual(gone.status_code, 302)
        self.assertFalse(TestParameter.objects.filter(pk=unused.pk).exists())
