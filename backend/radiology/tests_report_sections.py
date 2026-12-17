from django.test import SimpleTestCase

from radiology.report_sections import (
    apply_sections_to_report_payload,
    compose_report_html,
    default_sections,
    normalize_sections,
    sections_from_posted,
)
from radiology.reports import (
    _body_paragraphs,
    _extra_rows,
    _report_sections,
    _strip_leading_section_label,
    _study_title,
)


class ReportSectionsTests(SimpleTestCase):
    def test_default_sequence_and_compose(self):
        rows = default_sections(indication='Trauma', findings='No fracture')
        keys = [row['key'] for row in rows]
        self.assertEqual(keys[:4], [
            'clinical_information', 'comparison', 'technique', 'findings',
        ])
        html = compose_report_html(rows)
        self.assertIn('CLINICAL INFORMATION', html)
        self.assertIn('Trauma', html)
        self.assertIn('FINDINGS', html)
        self.assertIn('No fracture', html)

    def test_payload_stores_ordered_sections(self):
        payload = apply_sections_to_report_payload({}, [
            {'key': 'impression', 'html': '<p>Normal study</p>'},
            {'key': 'findings', 'html': '<p>Clear lungs</p>'},
        ])
        self.assertEqual(
            [row['key'] for row in payload['extra_values']['report_sections']],
            ['impression', 'findings'],
        )
        self.assertIn('IMPRESSION', payload['findings'])
        self.assertIn('Normal study', payload['impression'])

    def test_normalize_accepts_json_string(self):
        rows = normalize_sections('[{"key":"follow_up","html":"Review in 6 weeks"}]')
        self.assertEqual(rows[0]['key'], 'follow_up')
        self.assertEqual(rows[0]['label'], 'Follow-Up')

    def test_extra_rows_never_dumps_report_sections(self):
        class _R:
            extra_values = {
                'report_sections': [
                    {'key': 'findings', 'label': 'Findings', 'html': '<p>Clear</p>'},
                ],
                'BI_RADS': '2',
            }

        rows = _extra_rows({'extra_values': _R.extra_values}, _R())
        labels = [label.lower() for label, _ in rows]
        self.assertNotIn('report sections', labels)
        self.assertTrue(any(label.replace(' ', '_') == 'bi_rads' for label in labels))

    def test_report_sections_render_as_separate_blocks(self):
        class _R:
            indication = ''
            technique = ''
            findings = '<p><strong>CLINICAL INFORMATION:</strong></p>Pain'
            impression = ''
            recommendations = ''
            addendum = ''
            extra_values = {
                'report_sections': [
                    {'key': 'clinical_information', 'label': 'Clinical Information', 'html': 'Pain today'},
                    {'key': 'technique', 'label': 'Technique', 'html': 'Technique: Standard views'},
                    {'key': 'findings', 'label': 'Findings', 'html': 'No fracture'},
                    {'key': 'impression', 'label': 'Impression', 'html': 'Normal study'},
                ],
            }

        blocks = _report_sections(_R(), {})
        self.assertEqual(
            [heading for heading, _ in blocks],
            ['Clinical Information', 'Technique', 'Findings', 'Impression'],
        )
        self.assertEqual(blocks[1][1], 'Standard views')

    def test_study_title_ignores_procedure_name(self):
        class _Modality:
            def get_modality_type_display(self):
                return 'X-ray'

        class _Order:
            modality = _Modality()
            procedure_id = 1

            class procedure:
                name = 'Abdomen X-ray'

        class _Exam:
            order = _Order()

        class _Report:
            exam = _Exam()

        self.assertEqual(_study_title(_Report(), {'title_radiology': 'Radiology Report'}), 'Radiology Report')
        self.assertEqual(_study_title(_Report(), {}), 'X-ray report')
        self.assertNotEqual(_study_title(_Report(), {}), 'Abdomen X-ray')

    def test_free_text_bold_headings_become_template_sections(self):
        html = (
            '<p><b>Clinical Information:</b></p><p>Right upper quadrant pain.</p>'
            '<p><strong>Comparison</strong></p><p>No priors.</p>'
            '<p><b>Techniques</b></p><p>Curvilinear probe.</p>'
            '<p>The <b>liver</b> is normal.</p>'
            '<p><strong>Findings:</strong></p><p>No gallstones.</p>'
        )
        rows = sections_from_posted([{'key': 'free_text', 'html': html}])
        self.assertEqual(
            [row['key'] for row in rows],
            ['clinical_information', 'comparison', 'technique', 'findings'],
        )
        self.assertIn('Right upper quadrant pain', rows[0]['html'])
        self.assertIn('liver', rows[2]['html'])
        self.assertIn('No gallstones', rows[3]['html'])
        payload = apply_sections_to_report_payload({}, rows)
        blocks = _report_sections(type('R', (), {
            'indication': '', 'technique': '', 'findings': '', 'impression': '',
            'recommendations': '', 'addendum': '', 'extra_values': payload['extra_values'],
        })(), {})
        self.assertEqual(
            [heading for heading, _ in blocks],
            ['Clinical Information', 'Comparison', 'Technique', 'Findings'],
        )

    def test_plain_free_text_headings_split_like_a_template(self):
        html = (
            '<div>CLINICAL INDICATION</div><div>Anterior neck swelling.</div>'
            '<div>TECHNIQUE</div><div>Linear transducer.</div>'
            '<div>FINDINGS</div><div>Right lobe is normal.</div>'
            '<div>IMPRESSION</div><div>Sonographically normal thyroid gland.</div>'
            '<div>RECOMMENDATION</div><div>Correlate with thyroid function tests.</div>'
        )
        blocks = _report_sections(type('R', (), {
            'indication': '', 'technique': '', 'findings': html, 'impression': '',
            'recommendations': '', 'addendum': '',
            'extra_values': {'report_sections': [{'key': 'findings', 'label': 'Findings', 'html': html}]},
        })(), {})
        self.assertEqual(
            [heading for heading, _ in blocks],
            ['Clinical Information', 'Technique', 'Findings', 'Impression', 'Follow-Up'],
        )
        self.assertIn('Anterior neck swelling', blocks[0][1])
        self.assertIn('Right lobe', blocks[2][1])

    def test_unclosed_bold_heading_still_previews(self):
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.platypus import Paragraph

        chunks = _body_paragraphs('<p><b>OBSTETRIC USS</p><p>Live fetus.</b></p>')
        style = getSampleStyleSheet()['Normal']
        self.assertTrue(chunks)
        for chunk in chunks:
            Paragraph(chunk, style)
        self.assertIn('OBSTETRIC USS', chunks[0])
        self.assertIn('</b>', chunks[0])

    def test_strip_leading_technique_label(self):
        self.assertEqual(
            _strip_leading_section_label('Technique: Standard views', 'Technique'),
            'Standard views',
        )
