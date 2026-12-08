"""Per-stage Laboratory privileges: hide tabs and deny desk actions."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.test import Client, TestCase

from core.access import allowed_lab_stages
from core.models import Centre, UserCentreAccess
from laboratory.models import LabResult

User = get_user_model()


def _stage_perm(codename):
    content_type = ContentType.objects.get_for_model(LabResult)
    return Permission.objects.get(content_type=content_type, codename=codename)


class LabStageAccessTests(TestCase):
    def setUp(self):
        self.centre = Centre.objects.create(code='LSA', name='Lab Stage Access Centre')
        self.user = User.objects.create_user(
            username='stage_user', email='stage@example.test', password='Strong-test-password-2026!',
        )
        UserCentreAccess.objects.create(
            user=self.user, centre=self.centre, can_view=True, can_edit=True, can_approve=True,
        )
        # Unlock Laboratory workspace without granting every stage via a seeded role.
        self.user.user_permissions.add(_stage_perm('access_lab_entry'))
        self.user.user_permissions.add(
            Permission.objects.get(content_type__app_label='laboratory', codename='view_labresult')
        )
        self.client = Client()
        self.client.force_login(self.user)

    def test_only_granted_stage_tabs_are_visible(self):
        page = self.client.get('/laboratory/?stage=entry')
        self.assertEqual(page.status_code, 200)
        self.assertEqual(allowed_lab_stages(self.user), {'entry'})
        self.assertEqual([row[0] for row in page.context['lab_stages']], ['entry'])
        self.assertContains(page, 'href="?stage=entry"')
        self.assertNotContains(page, 'href="?stage=batch"')
        self.assertNotContains(page, 'href="?stage=auth"')
        self.assertNotContains(page, 'href="?stage=release"')

    def test_unauthorized_stage_url_is_redirected_away(self):
        page = self.client.get('/laboratory/?stage=auth')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'You do not have access to Laboratory · Authenticate')
        self.assertContains(page, 'Result Entry')

    def test_unauthorized_stage_action_is_denied(self):
        denied = self.client.post('/laboratory/', {
            'action': 'authenticate',
            'stage': 'auth',
            'result': '00000000-0000-0000-0000-000000000001',
        })
        self.assertEqual(denied.status_code, 302)
        # Flash is consumed on the next GET.
        follow = self.client.get('/laboratory/?stage=entry')
        self.assertContains(follow, 'You do not have access to Laboratory · Authenticate')

    def test_group_and_user_stage_grants_combine(self):
        role = Group.objects.create(name='Auth Only Desk')
        role.permissions.add(_stage_perm('access_lab_auth'))
        self.user.groups.add(role)
        self.assertEqual(allowed_lab_stages(self.user), {'entry', 'auth'})
        page = self.client.get('/laboratory/?stage=auth')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Authenticate')
        self.assertContains(page, 'Result Entry')
