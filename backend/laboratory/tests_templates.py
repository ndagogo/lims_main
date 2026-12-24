"""Result template field types, age/sex ranges, versioning, and auth freeze."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase

from core.models import Centre, UserCentreAccess
from laboratory.cbc_seed import ensure_cbc_catalogue
from laboratory.models import (
    LabOrder, LabResult, ReferenceRange, ResultTemplate, ResultValue, Sample,
    SampleCodeConfig, ServiceGroup, Tariff, Test, TestParameter, TestPrice,
)
from laboratory.services import apply_calculated_parameters, evaluate_calculation, matching_range
from laboratory.templates_svc import (
    build_configuration_snapshot, clone_template_version, freeze_result_configuration,
    publish_template, resolve_entry_template,
)
from patients.models import Patient, Visit


class TemplateRequirementsTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='TPL', name='Template Centre')
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='9')
        group = ServiceGroup.objects.create(name='Haematology', code='1')
        self.test = Test.objects.create(
            code='CBC', name='Complete Blood Count', department='HAEMATOLOGY',
            department_code='1', service_group=group, service_group_code='1', specimen='EDTA',
        )
        tariff = Tariff.objects.create(name='Standard')
        TestPrice.objects.create(tariff=tariff, test=self.test, price=Decimal('1000'))
        self.template = ensure_cbc_catalogue(publish=True)
        self.patient = Patient.objects.create(
            uhid='TPL-0001', first_name='Ada', last_name='Okeke',
            sex='F', date_of_birth=date(1990, 5, 1),
        )
        self.visit = Visit.objects.create(patient=self.patient, centre=self.centre, visit_id='V-TPL-1')
        self.order = LabOrder.objects.create(visit=self.visit, test=self.test, tariff=tariff, price=Decimal('1000'))
        self.sample = Sample(order=self.order, centre=self.centre, status='PROCESSING')
        self.sample.save()
        User = get_user_model()
        self.user = User.objects.create_user('tpl-user', password='x')
        UserCentreAccess.objects.create(user=self.user, centre=self.centre, can_view=True, can_edit=True, can_approve=True)

    def test_field_types_cover_requirement_set(self):
        types = set(
            TestParameter.objects.filter(template_fields__template=self.template)
            .values_list('result_type', flat=True)
        )
        for needed in ('NUMBER', 'TEXT', 'MULTI_CHOICE', 'QUALITATIVE', 'TABLE', 'CALCULATED', 'COMMENT', 'SECTION'):
            self.assertIn(needed, types)
        # Single-select is covered by QUALITATIVE (controlled values) and/or CHOICE.
        self.assertTrue({'QUALITATIVE', 'CHOICE'} & types)
        self.assertTrue(TestParameter.objects.filter(code='HGB', unit='g/dL').exists())
        self.assertTrue(TestParameter.objects.filter(code='NEUT_ABS', result_type='CALCULATED').exists())

    def test_age_sex_ranges_are_catalogue_driven(self):
        hgb = TestParameter.objects.get(code='HGB')
        matched = matching_range(hgb, self.patient)
        self.assertIsNotNone(matched)
        self.assertEqual(matched.sex, 'F')
        self.assertEqual(matched.population_label, 'Adult female')
        # Newer version wins for same population match.
        ReferenceRange.objects.create(
            parameter=hgb, population_label='Adult female', sex='F',
            age_min_years=Decimal('18'), low=Decimal('11.5'), high=Decimal('15.0'),
            display_text='11.5–15.0', version=2, is_active=True,
        )
        matched2 = matching_range(hgb, self.patient)
        self.assertEqual(matched2.version, 2)
        self.assertEqual(matched2.display_text, '11.5–15.0')

    def test_calculation_and_template_versioning(self):
        self.assertEqual(evaluate_calculation('WBC * NEUT_PCT / 100', {'WBC': '8.0', 'NEUT_PCT': '50'}), '4')
        wbc = TestParameter.objects.get(code='WBC')
        neut = TestParameter.objects.get(code='NEUT_PCT')
        abs_n = TestParameter.objects.get(code='NEUT_ABS')
        rows = [{'parameter': wbc.pk, 'value': '10'}, {'parameter': neut.pk, 'value': '40'}]
        apply_calculated_parameters(
            list(TestParameter.objects.filter(template_fields__template=self.template)),
            rows,
        )
        by_id = {int(r['parameter']): r['value'] for r in rows}
        self.assertEqual(by_id[abs_n.pk], '4.0')

        self.assertEqual(self.template.status, 'PUBLISHED')
        clone = clone_template_version(self.template)
        self.assertEqual(clone.version, 2)
        self.assertEqual(clone.status, 'DRAFT')
        self.assertEqual(clone.fields.count(), self.template.fields.count())
        publish_template(clone)
        self.template.refresh_from_db()
        self.assertEqual(self.template.status, 'RETIRED')
        self.assertEqual(resolve_entry_template(self.test).pk, clone.pk)

    def test_authentication_freezes_template_and_range_versions(self):
        hgb = TestParameter.objects.get(code='HGB')
        result = LabResult.objects.create(
            sample=self.sample, template=self.template, status='REVIEWED',
            entered_by=self.user, narrative='Within expected limits.',
        )
        ResultValue.objects.create(
            result=result, parameter=hgb, value='13.2', flag='NORMAL',
            reference_display='12.0–15.5',
        )
        freeze_result_configuration(result)
        result.refresh_from_db()
        self.assertEqual(result.template_version, self.template.version)
        snap = result.configuration_snapshot
        self.assertEqual(snap['template']['version'], self.template.version)
        self.assertEqual(snap['template']['name'], 'Standard CBC')
        hgb_snap = next(p for p in snap['parameters'] if p['code'] == 'HGB')
        self.assertIsNotNone(hgb_snap['matched_range_version'])
        self.assertTrue(hgb_snap['reference_ranges'])
        # Snapshot is independent of later catalogue edits.
        hgb.unit = 'g/L'
        hgb.save(update_fields=['unit', 'updated_at'])
        snap2 = build_configuration_snapshot(result)
        live = next(p for p in snap2['parameters'] if p['code'] == 'HGB')
        self.assertEqual(live['unit'], 'g/L')
        self.assertEqual(hgb_snap['unit'], 'g/dL')
        self.assertIn('method_name', hgb_snap)
        from laboratory.reports import build_result_pdf
        result.status = 'AUTHENTICATED'
        result.authenticated_by = self.user
        plain = build_result_pdf(result, letterhead=False)
        headed = build_result_pdf(result, letterhead=True)
        self.assertTrue(plain.startswith(b'%PDF'))
        self.assertTrue(headed.startswith(b'%PDF'))
        self.assertEqual(result.configuration_snapshot['parameters'][
            next(i for i, p in enumerate(result.configuration_snapshot['parameters']) if p['code'] == 'HGB')
        ]['unit'], 'g/dL')

    def test_plain_copy_omits_template_header_and_footer(self):
        from laboratory.reports import build_result_pdf

        result = LabResult.objects.create(sample=self.sample, status='AUTHENTICATED', entered_by=self.user)
        result.configuration_snapshot = {
            'format': {
                'centre_name': 'CENTRE-HEADER-MARK',
                'footer_text': 'CENTRE-FOOTER-MARK',
                'show_logo': False,
                'show_authenticator_signature': False,
            },
            'template': {
                'report_header': 'TPL-HEADER-MARK',
                'report_footer': 'TPL-FOOTER-MARK',
                'report_title': 'CBC',
            },
            'parameters': [],
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        import io
        from pypdf import PdfReader

        def text_of(payload):
            reader = PdfReader(io.BytesIO(payload))
            return '\n'.join(page.extract_text() or '' for page in reader.pages)

        plain = text_of(build_result_pdf(result, letterhead=False))
        headed = text_of(build_result_pdf(result, letterhead=True))
        self.assertIn('Ada Okeke', plain)
        for mark in ('CENTRE-HEADER-MARK', 'CENTRE-FOOTER-MARK', 'TPL-HEADER-MARK', 'TPL-FOOTER-MARK'):
            self.assertNotIn(mark, plain)
            self.assertIn(mark, headed)

    def test_reference_interval_caption_is_not_cut_off(self):
        from laboratory.reports import build_result_pdf

        result = LabResult.objects.create(sample=self.sample, status='RELEASED', entered_by=self.user)
        result.configuration_snapshot = {
            'format': {'show_authenticator_signature': False, 'margin_mm': 16, 'body_font_size': 10},
            'template': {
                'report_title': 'LIVER FUNCTION TEST',
                'report_profile': 'QUANT_GRID',
                'column_caption_1': 'TEST DESCRIPTION',
                'column_caption_2': 'RESULT',
                'column_caption_3': 'UNITS',
                'column_caption_4': 'Biological Reference Interval',
            },
            'parameters': [{
                'name': 'Sodium',
                'value': '137',
                'unit': 'mmol/L',
                'matched_display': '135 - 145 mmol/L',
                'method_name': 'VCsn Technology and Microscopy',
                'result_position': 'BENEATH',
                'show_reference_range': True,
                'include_in_report': True,
            }],
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        import io
        from pypdf import PdfReader
        text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(io.BytesIO(build_result_pdf(result, letterhead=False))).pages
        )
        self.assertIn('Biological Reference Interval', text)
        self.assertIn('Method', text)
        self.assertIn('VCsn Technology and', text)
        self.assertIn('Microscopy', text)
        self.assertNotIn('…', text)

    def test_interpretation_and_specimen_notes_print_in_full(self):
        from laboratory.reports import build_result_pdf

        interpretation = (
            'This is a minimal film review. Red cells are normocytic and the platelet estimate agrees with the count.'
        )
        notes = (
            'I want to test that the specimen note prints in full, including the later words about the EDTA sample.'
        )
        result = LabResult.objects.create(sample=self.sample, status='RELEASED', entered_by=self.user)
        result.configuration_snapshot = {
            'format': {'show_authenticator_signature': False, 'margin_mm': 16, 'body_font_size': 10},
            'template': {
                'report_title': 'COMPLETE BLOOD COUNT',
                'report_profile': 'QUANT_GRID',
                'column_caption_1': 'Test',
                'column_caption_2': 'Result',
                'column_caption_3': 'Units',
                'column_caption_4': 'Biological Reference Interval',
            },
            'parameters': [
                {
                    'name': 'Interpretation',
                    'result_type': 'TEXT',
                    'value': interpretation,
                    'include_in_report': True,
                    'show_reference_range': False,
                },
                {
                    'name': 'Specimen notes',
                    'result_type': 'COMMENT',
                    'value': notes,
                    'include_in_report': True,
                    'show_reference_range': False,
                },
            ],
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        import io
        from pypdf import PdfReader
        text = ' '.join(
            (page.extract_text() or '').replace('\n', ' ')
            for page in PdfReader(io.BytesIO(build_result_pdf(result, letterhead=False))).pages
        )
        text = ' '.join(text.split())
        self.assertIn('platelet estimate agrees with the count', text)
        self.assertIn('later words about the EDTA sample', text)
        self.assertNotIn('…', text)

    def test_a_long_reference_interval_is_printed_in_full(self):
        from laboratory.reports import build_result_pdf

        interval = (
            '<div>90-120 /1.73 m2</div>'
            '<div>GFR Category (/1.73 m2)</div>'
            '<div>G1: &gt;= 90 Normal or High</div>'
            '<div>G3b: 30 - 44 Moderately to severely decreased</div>'
            '<div>G5: &lt; 15 Kidney failure</div>'
        )
        result = LabResult.objects.create(sample=self.sample, status='RELEASED', entered_by=self.user)
        result.configuration_snapshot = {
            'format': {'show_authenticator_signature': False, 'margin_mm': 16, 'body_font_size': 10},
            'template': {
                'report_title': 'RENAL FUNCTION TEST',
                'report_profile': 'QUANT_GRID',
                'column_caption_4': 'Biological Reference Interval',
            },
            'parameters': [{
                'name': 'Estimated GFR (CKD-EPI)',
                'value': '115',
                'unit': 'mL/min',
                'matched_display': interval,
                'method_name': 'Jaffe Kinetic IDMS traceable',
                'result_position': 'BENEATH',
                'show_reference_range': True,
                'include_in_report': True,
            }],
        }
        result.save(update_fields=['configuration_snapshot', 'updated_at'])
        import io
        from pypdf import PdfReader
        text = '\n'.join(
            page.extract_text() or ''
            for page in PdfReader(io.BytesIO(build_result_pdf(result, letterhead=False))).pages
        )
        self.assertIn('Estimated GFR', text)
        self.assertIn('(CKD-EPI)', text)
        self.assertIn('GFR Category (/1.73 m2)', text)
        self.assertIn('G1: >= 90 Normal or High', text)
        self.assertIn('Moderately to', text)
        self.assertIn('severely decreased', text)
        self.assertIn('G5: < 15 Kidney failure', text)
        self.assertNotIn('…', text)
