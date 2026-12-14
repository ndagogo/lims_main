"""Centre interpretation on a laboratory test, and on the printed result."""
import io
import json
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase
from pypdf import PdfReader

from core.models import Centre, UserCentreAccess
from laboratory.interpretation import sanitize_interpretation
from laboratory.models import (
    LabOrder, LabResult, Sample, SampleCodeConfig, ServiceGroup, Tariff, Test, TestInterpretation, TestPrice,
)
from laboratory.reports import build_result_pdf, result_table
from patients.models import Patient, Visit

User = get_user_model()


def _pdf_text(payload):
    reader = PdfReader(io.BytesIO(payload))
    return '\n'.join(page.extract_text() or '' for page in reader.pages)


class InterpretationSanitizerTests(TestCase):
    def test_script_and_handlers_are_removed(self):
        cleaned = sanitize_interpretation(
            '<script>alert(1)</script><b onclick="alert(1)">Sensitive</b> '
            '<p>10<sup>4</sup> CFU/mL</p>'
        )
        self.assertNotIn('script', cleaned.lower())
        self.assertNotIn('onclick', cleaned)
        self.assertIn('<b>Sensitive</b>', cleaned)
        self.assertIn('<sup>4</sup>', cleaned)
        self.assertEqual(sanitize_interpretation('<p><br></p>'), '')


class TestInterpretationCatalogTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='ENU', name='Enugu HQ')
        self.other = Centre.objects.create(code='LAG', name='Lagos')
        self.group = ServiceGroup.objects.create(name='Microbiology', code='2')
        self.admin = User.objects.create_user(
            username='interp.admin', email='interp.admin@example.test', password='A-long-unique-password-2026!',
        )
        self.admin.groups.add(Group.objects.get_or_create(name='Platform Administrator')[0])
        UserCentreAccess.objects.create(
            user=self.admin, centre=self.centre, can_view=True, can_edit=True, is_default=True,
        )
        self.screen = Client()
        self.screen.force_login(self.admin)

    def test_create_and_update_keep_each_centres_text(self):
        page = self.screen.get('/catalog/tests/')
        self.assertContains(page, 'Interpretation')
        self.assertContains(page, 'Location')
        self.assertContains(page, 'contenteditable="true"')
        self.assertContains(page, 'Enugu HQ')

        created = self.screen.post('/catalog/tests/', {
            'action': 'create',
            'name': 'Urine culture',
            'department': 'MICROBIOLOGY',
            'department_code': '1',
            'service_group': str(self.group.pk),
            'is_active': 'on',
            'is_active_submitted': '1',
            'interpretations': json.dumps({
                str(self.centre.pk): '<p><b>Interpretation of culture report:</b></p><p>10<sup>5</sup> CFU/mL indicates significant bacteriuria.</p>',
                str(self.other.pk): '<p><br></p>',
            }),
        })
        self.assertEqual(created.status_code, 302)
        test = Test.objects.get(name='Urine culture')
        saved = TestInterpretation.objects.get(test=test, centre=self.centre)
        self.assertIn('significant bacteriuria', saved.body)
        self.assertIn('<b>', saved.body)
        self.assertFalse(TestInterpretation.objects.filter(test=test, centre=self.other).exists())

        edit = self.screen.get(f'/catalog/tests/?test={test.pk}')
        self.assertContains(edit, 'significant bacteriuria')
        updated = self.screen.post('/catalog/tests/', {
            'action': 'update',
            'test': str(test.pk),
            'name': 'Urine culture',
            'department': 'MICROBIOLOGY',
            'department_code': '1',
            'service_group': str(self.group.pk),
            'is_active': 'on',
            'interpretations': json.dumps({
                str(self.centre.pk): '<p>Less than 10<sup>4</sup> CFU/mL indicates insignificant bacteriuria.</p>',
                str(self.other.pk): '<p>Lagos note for this culture.</p>',
            }),
        })
        self.assertEqual(updated.status_code, 302)
        saved.refresh_from_db()
        self.assertIn('insignificant bacteriuria', saved.body)
        other = TestInterpretation.objects.get(test=test, centre=self.other)
        self.assertIn('Lagos note', other.body)

        cleared = self.screen.post('/catalog/tests/', {
            'action': 'update',
            'test': str(test.pk),
            'name': 'Urine culture',
            'department': 'MICROBIOLOGY',
            'department_code': '1',
            'service_group': str(self.group.pk),
            'is_active': 'on',
            'interpretations': json.dumps({str(self.centre.pk): '', str(self.other.pk): other.body}),
        })
        self.assertEqual(cleared.status_code, 302)
        self.assertFalse(TestInterpretation.objects.filter(test=test, centre=self.centre).exists())
        self.assertTrue(TestInterpretation.objects.filter(test=test, centre=self.other).exists())


class ResultInterpretationTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='ENU', name='Enugu HQ')
        self.other = Centre.objects.create(code='LAG', name='Lagos')
        SampleCodeConfig.objects.create(centre=self.centre, numeric_code='3')
        SampleCodeConfig.objects.create(centre=self.other, numeric_code='4')
        group = ServiceGroup.objects.create(name='Microbiology', code='3')
        self.test = Test.objects.create(
            name='Urine culture', department='MICROBIOLOGY', department_code='1', service_group=group,
        )
        tariff = Tariff.objects.create(name='Walk-in')
        TestPrice.objects.create(tariff=tariff, test=self.test, price=Decimal('5000'))
        patient = Patient.objects.create(first_name='Ada', last_name='Okeke', sex='F', date_of_birth=date(1990, 1, 1))
        visit = Visit.objects.create(patient=patient, centre=self.centre)
        order = LabOrder.objects.create(visit=visit, test=self.test, tariff=tariff, price=Decimal('5000'))
        self.sample = Sample(order=order, centre=self.centre, status='RELEASED')
        self.sample.save()
        self.result = LabResult.objects.create(sample=self.sample, status='RELEASED')
        self.result.configuration_snapshot = {'template': {'interpretation': 'Format note'}, 'parameters': []}
        self.result.save(update_fields=['configuration_snapshot'])

    def test_filled_interpretation_prints_and_empty_is_omitted(self):
        bare = result_table(self.result)
        self.assertEqual(bare['interpretation_html'], '')
        self.assertEqual(bare['interpretation'], 'Format note')
        self.assertNotIn('significant bacteriuria', _pdf_text(build_result_pdf(self.result, letterhead=False)))

        TestInterpretation.objects.create(
            test=self.test, centre=self.centre,
            body='<p><b>Interpretation of culture report:</b> 10<sup>5</sup> CFU/mL indicates significant bacteriuria.</p>',
        )
        shown = result_table(self.result)
        self.assertIn('significant bacteriuria', shown['interpretation_html'])
        self.assertIn('<b>', shown['interpretation_html'])
        self.assertEqual(shown['interpretation'], '')
        printed = _pdf_text(build_result_pdf(self.result, letterhead=False))
        self.assertIn('Interpretation', printed)
        self.assertIn('significant bacteriuria', printed)
        self.assertNotIn('Format note', printed)

        TestInterpretation.objects.filter(test=self.test, centre=self.centre).delete()
        self.assertEqual(result_table(self.result)['interpretation_html'], '')
        self.assertNotIn('significant bacteriuria', _pdf_text(build_result_pdf(self.result, letterhead=False)))
