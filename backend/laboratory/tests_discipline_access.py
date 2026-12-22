from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client, TestCase

from core.models import Centre, UserCentreAccess

User = get_user_model()


class DisciplineDeskAccessTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='NWS', name='NOWAS')
        self.other = Centre.objects.create(
            code='ABJ', name='Abuja',
            allow_histopathology=False, allow_cytopathology=False, allow_microbiology=True,
        )
        self.user = User.objects.create_user(
            username='lab.desks', email='lab.desks@example.test', password='A-long-unique-password-2026!',
        )
        self.user.groups.add(Group.objects.get_or_create(name='Laboratory Scientist')[0])
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, can_edit=True, is_default=True,
        )
        self.screen = Client()
        self.screen.force_login(self.user)

    def test_laboratory_hides_a_desk_the_centre_turned_off(self):
        page = self.screen.get('/laboratory/')
        self.assertContains(page, 'Histopathology')
        self.assertContains(page, 'Cytopathology')
        self.assertContains(page, 'Microbiology')
        self.assertEqual(self.screen.get('/laboratory/desks/microbiology/').status_code, 200)

        self.centre.allow_histopathology = False
        self.centre.allow_microbiology = False
        self.centre.save(update_fields=['allow_histopathology', 'allow_microbiology'])

        page = self.screen.get('/laboratory/')
        self.assertNotContains(page, 'Histopathology')
        self.assertNotContains(page, 'Microbiology')
        self.assertContains(page, 'Cytopathology')
        self.assertEqual(self.screen.get('/laboratory/desks/microbiology/').status_code, 404)
        self.assertEqual(self.screen.get('/laboratory/desks/cytopathology/').status_code, 200)

    def test_a_second_centre_can_keep_a_desk_the_first_centre_hides(self):
        UserCentreAccess.objects.create(user=self.user, centre=self.other, can_view=True)
        self.centre.allow_microbiology = False
        self.centre.save(update_fields=['allow_microbiology'])
        page = self.screen.get('/laboratory/')
        self.assertContains(page, 'Microbiology')
        self.assertEqual(self.screen.get('/laboratory/desks/microbiology/').status_code, 200)

    def test_centre_form_saves_each_desk_switch(self):
        admin = User.objects.create_superuser(
            username='desk.admin', email='desk.admin@example.test', password='A-long-unique-password-2026!',
        )
        screen = Client()
        screen.force_login(admin)
        page = screen.get(f'/catalog/centres/?centre={self.centre.pk}')
        self.assertContains(page, 'name="allow_histopathology"')
        saved = screen.post('/catalog/centres/', {
            'action': 'update',
            'centre': str(self.centre.pk),
            'code': self.centre.code,
            'name': self.centre.name,
            'timezone': 'Africa/Lagos',
            'is_active': 'on',
            'show_centre_name_submitted': '1',
            'discipline_desks_submitted': '1',
            'allow_cytopathology': 'on',
        })
        self.assertEqual(saved.status_code, 302)
        self.centre.refresh_from_db()
        self.assertFalse(self.centre.allow_histopathology)
        self.assertTrue(self.centre.allow_cytopathology)
        self.assertFalse(self.centre.allow_microbiology)
