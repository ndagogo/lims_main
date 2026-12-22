"""Opt-in result profiles leave LEGACY print, entry, and live formats alone."""
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.bulk_upload import get_dataset
from laboratory.hiv_rapid import ensure_hiv_rapid_catalogue
from laboratory.models import (
    LabResult, ParameterHelpValue, ReferenceBand, ResultTemplate, ServiceGroup, Test, TestParameter,
)
from laboratory.profiles import columns_for, profile_of
from laboratory.services import classify_value


class ProfileGateTests(TestCase):
    def test_legacy_ignores_stored_method_column(self):
        legacy = columns_for({
            'report_profile': 'LEGACY',
            'columns': [{'role': 'METHOD', 'caption': 'Method'}],
            'column_caption_4': 'Biological Reference Interval',
        })
        self.assertEqual([column['role'] for column in legacy], ['NAME', 'RESULT', 'UNIT', 'REFERENCE'])
        self.assertNotIn('METHOD', [column['role'] for column in legacy])

    def test_quant_grid_reads_roles_and_defaults_to_method(self):
        default = columns_for({'report_profile': 'QUANT_GRID'})
        self.assertIn('METHOD', [column['role'] for column in default])
        custom = columns_for({
            'report_profile': 'QUANT_GRID',
            'columns': [
                {'role': 'NAME', 'caption': 'Test'},
                {'role': 'RESULT', 'caption': 'Result'},
            ],
        })
        self.assertEqual([column['role'] for column in custom], ['NAME', 'RESULT'])

    def test_missing_profile_is_legacy(self):
        self.assertEqual(profile_of({}), 'LEGACY')
        self.assertEqual(profile_of(None), 'LEGACY')

    def test_new_format_defaults_to_legacy(self):
        group = ServiceGroup.objects.create(name='Chemistry gate', code='3')
        test = Test.objects.create(name='Sodium gate', service_group=group)
        template = test.default_template
        self.assertIsNotNone(template)
        self.assertEqual(template.report_profile, 'LEGACY')
        self.assertEqual(template.status, 'PUBLISHED')
        self.assertEqual(test.discipline, 'GENERAL')


class HelpAndBandTests(TestCase):
    def setUp(self):
        group = ServiceGroup.objects.create(name='Serology gate', code='4')
        self.test = Test.objects.create(name='Screen gate', service_group=group)
        self.parameter = TestParameter.objects.create(code='HIVRES', name='HIV result', result_type='QUALITATIVE')
        ParameterHelpValue.objects.create(parameter=self.parameter, code='NR', printed_text='Non-Reactive', is_expected=True, sort_order=1)
        ParameterHelpValue.objects.create(parameter=self.parameter, code='R', printed_text='Reactive', is_expected=False, sort_order=2)
        self.egfr = TestParameter.objects.create(code='EGFRGATE', name='eGFR', result_type='CALCULATED', unit='ml/min')
        ReferenceBand.objects.create(parameter=self.egfr, label='G1', low=Decimal('90'), display_text='Normal or high', flag='NORMAL', sort_order=1)
        ReferenceBand.objects.create(parameter=self.egfr, label='G5', high=Decimal('15'), display_text='Kidney failure', flag='HIGH', sort_order=2)

    def test_expected_code_is_normal_and_other_code_is_high(self):
        flag, text = classify_value(self.parameter, 'Non-Reactive', None)
        self.assertEqual(flag, 'NORMAL')
        self.assertEqual(text, 'Non-Reactive')
        flag, text = classify_value(self.parameter, 'Reactive', None)
        self.assertEqual(flag, 'HIGH')
        self.assertEqual(text, 'Reactive')

    def test_band_classifies_beside_the_number(self):
        flag, text = classify_value(self.egfr, '100', None)
        self.assertEqual(flag, 'NORMAL')
        self.assertEqual(text, 'Normal or high')
        flag, text = classify_value(self.egfr, '10', None)
        self.assertEqual(flag, 'HIGH')
        self.assertEqual(text, 'Kidney failure')


class HivAndBulkTests(TestCase):
    def setUp(self):
        ServiceGroup.objects.create(name='Immuno gate', code='5')

    def test_hiv_catalogue_is_a_draft_qual_grid(self):
        test, template = ensure_hiv_rapid_catalogue()
        self.assertEqual(template.status, 'DRAFT')
        self.assertEqual(template.report_profile, 'QUAL_GRID')
        self.assertEqual(test.discipline, 'IMMUNOLOGY')
        self.assertTrue(test.parameter_groups.filter(code='KIT').exists())

    def test_unknown_test_code_is_rejected(self):
        dataset = get_dataset('lab_parameters')
        report = dataset.validate_rows(
            dataset.headers,
            [{'TestCode': 'NO-SUCH', 'ParameterCode': 'NA', 'Name': 'Sodium', 'ResultType': 'NUMBER', 'Unit': '', 'Method': '', 'DisplayOrder': '1', 'Required': 'yes', 'ShowInReport': 'yes'}],
        )
        self.assertEqual(report.error_count, 1)
        self.assertIn('Unknown test code', report.outcomes[0].message)

    def test_format_sheet_creates_a_draft_only(self):
        test, _template = ensure_hiv_rapid_catalogue()
        dataset = get_dataset('lab_formats')
        report = dataset.validate_rows(
            dataset.headers,
            [{'TestCode': test.code, 'FormatName': 'HIV rapid upload', 'Profile': 'QUAL_GRID', 'ReportTitle': 'HIV RAPID TEST'}],
        )
        self.assertEqual(report.ready_count, 1)
        dataset.apply_rows([report.outcomes[0].payload])
        created = ResultTemplate.objects.get(test=test, name='HIV rapid upload')
        self.assertEqual(created.status, 'DRAFT')
        self.assertEqual(created.report_profile, 'QUAL_GRID')


class LegacyPrintTests(TestCase):
    def test_unprofiled_snapshot_prints_method_beneath_the_row(self):
        from laboratory.reports import build_result_pdf
        import io
        from pypdf import PdfReader
        from core.models import Centre
        from laboratory.models import LabOrder, Sample, SampleCodeConfig, Tariff, TestPrice
        from patients.models import Patient, Visit
        from datetime import date

        centre = Centre.objects.create(code='LEG', name='Legacy Print')
        SampleCodeConfig.objects.create(centre=centre, numeric_code='8')
        group = ServiceGroup.objects.create(name='Legacy print', code='6')
        test = Test.objects.create(name='Legacy sodium', service_group=group)
        tariff = Tariff.objects.create(name='Legacy tariff')
        TestPrice.objects.create(tariff=tariff, test=test, price=Decimal('10'))
        patient = Patient.objects.create(uhid='LEG-1', first_name='Ada', last_name='Okeke', sex='F', date_of_birth=date(1990, 1, 1))
        visit = Visit.objects.create(patient=patient, centre=centre, visit_id='V-LEG')
        order = LabOrder.objects.create(visit=visit, test=test, tariff=tariff, price=Decimal('10'))
        sample = Sample(order=order, centre=centre, status='RELEASED')
        sample.save()
        user = get_user_model().objects.create_user('legacy-print', password='x')
        result = LabResult.objects.create(sample=sample, status='RELEASED', entered_by=user)
        result.configuration_snapshot = {
            'format': {'show_authenticator_signature': False, 'margin_mm': 16, 'body_font_size': 10},
            'template': {
                'report_title': 'LIVER FUNCTION TEST',
                'column_caption_4': 'Biological Reference Interval',
            },
            'parameters': [{
                'name': 'Sodium', 'value': '137', 'unit': 'mmol/L',
                'matched_display': '135 - 145',
                'method_name': 'VCsn Technology and Microscopy',
                'result_position': 'BENEATH',
                'include_in_report': True,
            }],
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(io.BytesIO(build_result_pdf(result, letterhead=False))).pages
        )
        self.assertIn('Biological Reference Interval', text)
        self.assertIn('Method:', text)
        self.assertIn('VCsn Technology and Microscopy', text)


class DisciplineDeskTests(TestCase):
    def test_desk_lists_only_its_discipline(self):
        from datetime import date
        from core.models import Centre
        from laboratory.models import LabOrder, Sample, SampleCodeConfig, Tariff, TestPrice
        from patients.models import Patient, Visit

        centre = Centre.objects.create(code='DSK', name='Desk Centre')
        SampleCodeConfig.objects.create(centre=centre, numeric_code='7')
        group = ServiceGroup.objects.create(name='Histo group', code='7')
        histo = Test.objects.create(name='Skin biopsy', service_group=group, discipline='HISTOPATHOLOGY')
        chem = Test.objects.create(name='Desk sodium', service_group=group, discipline='GENERAL')
        tariff = Tariff.objects.create(name='Desk tariff')
        TestPrice.objects.create(tariff=tariff, test=histo, price=Decimal('10'))
        TestPrice.objects.create(tariff=tariff, test=chem, price=Decimal('10'))
        patient = Patient.objects.create(uhid='DSK-1', first_name='Ada', last_name='Okeke', sex='F', date_of_birth=date(1990, 1, 1))
        visit = Visit.objects.create(patient=patient, centre=centre, visit_id='V-DSK')
        for test in (histo, chem):
            order = LabOrder.objects.create(visit=visit, test=test, tariff=tariff, price=Decimal('10'))
            sample = Sample(order=order, centre=centre, status='COLLECTED')
            sample.save()
        user = get_user_model().objects.create_superuser('desk-admin', 'desk@example.com', 'x')
        self.client.force_login(user)
        response = self.client.get('/laboratory/desks/histopathology/?stage=accession')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Skin biopsy')
        self.assertNotContains(response, 'Desk sodium')
