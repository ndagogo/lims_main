"""Admin signature upload and naira thousands separators."""
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.template import Context, Template
from django.test import Client, TestCase

from core.money import format_naira

User = get_user_model()

PNG = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS'
    b'\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82'
)


class NairaFormatTests(TestCase):
    def test_whole_naira_uses_thousands_separators(self):
        self.assertEqual(format_naira(1000), '₦1,000')
        self.assertEqual(format_naira(16800), '₦16,800')
        self.assertEqual(format_naira(123000), '₦123,000')
        self.assertEqual(format_naira('16800.00'), '₦16,800')
        self.assertEqual(format_naira('16800.50'), '₦16,800.50')
        rendered = Template('{{ amount|naira }}').render(Context({'amount': 123000}))
        self.assertEqual(rendered, '₦123,000')


class AdminSignatureUploadTests(TestCase):
    def setUp(self):
        self.admin = User.objects.create_superuser(
            username='platform', email='platform@example.test', password='A-long-unique-password-2026!',
        )
        self.staff = User.objects.create_user(
            username='bench', email='bench@example.test', password='A-long-unique-password-2026!',
        )
        self.screen = Client()
        self.screen.force_login(self.admin)

    def test_admin_can_upload_and_remove_a_user_signature(self):
        page = self.screen.get(f'/users/?user={self.staff.pk}')
        self.assertContains(page, 'Report signature')
        self.assertContains(page, 'Upload signature')
        self.assertContains(page, 'No signature on file.')

        upload = SimpleUploadedFile('sig.png', BytesIO(PNG).getvalue(), content_type='image/png')
        saved = self.screen.post('/users/', {
            'action': 'upload_signature',
            'user': str(self.staff.pk),
            'signature': upload,
        })
        self.assertEqual(saved.status_code, 302)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.signature)
        self.assertTrue(self.staff.signature.name.endswith('.png'))

        shown = self.screen.get(f'/users/?user={self.staff.pk}')
        self.assertContains(shown, 'Remove signature')

        cleared = self.screen.post('/users/', {
            'action': 'clear_signature',
            'user': str(self.staff.pk),
        })
        self.assertEqual(cleared.status_code, 302)
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.signature)

    def test_rejects_a_file_that_is_not_an_image(self):
        saved = self.screen.post('/users/', {
            'action': 'upload_signature',
            'user': str(self.staff.pk),
            'signature': SimpleUploadedFile('notes.txt', b'not an image', content_type='text/plain'),
        })
        self.assertEqual(saved.status_code, 302)
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.signature)

    def test_ordinary_user_cannot_upload_a_signature(self):
        other = Client()
        other.force_login(self.staff)
        saved = other.post('/users/', {
            'action': 'upload_signature',
            'user': str(self.admin.pk),
            'signature': SimpleUploadedFile('sig.png', PNG, content_type='image/png'),
        })
        self.assertEqual(saved.status_code, 403)
        self.admin.refresh_from_db()
        self.assertFalse(self.admin.signature)
