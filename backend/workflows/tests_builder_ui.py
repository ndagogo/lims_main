from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase

from laboratory.models import ServiceGroup, Test
from workflows.models import WorkflowAssignment, WorkflowDefinition, WorkflowStep, WorkflowTransition
from workflows.services import clone_workflow_version, publish_workflow

User = get_user_model()


class WorkflowBuilderUITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(
            username='wf.builder', email='wf.builder@example.test',
            password='A-long-unique-password-2026!', is_superuser=True,
        )
        Group.objects.get_or_create(name='Platform Administrator')
        self.user.groups.add(Group.objects.get(name='Platform Administrator'))
        self.client.login(username='wf.builder', password='A-long-unique-password-2026!')
        self.wf = WorkflowDefinition.objects.create(
            code='BUILDER_TEST', name='Builder test', version=1, status='DRAFT', is_active=False,
        )
        self.s1 = WorkflowStep.objects.create(
            workflow=self.wf, code='ORDERED', name='Registration', sort_order=10,
            allowed_roles=['Front Desk'],
        )
        self.s2 = WorkflowStep.objects.create(
            workflow=self.wf, code='AUTHENTICATED', name='Authenticate', sort_order=20,
            allowed_roles=['Lab Manager'],
        )
        self.s3 = WorkflowStep.objects.create(
            workflow=self.wf, code='RELEASED', name='Release', sort_order=30,
            allowed_roles=['Pathologist'],
        )
        from workflows.services import sync_linear_transitions
        sync_linear_transitions(self.wf)

    def test_builder_page_and_actions(self):
        page = self.client.get(f'/platform/workflows/?workflow={self.wf.pk}')
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, 'Workflow builder')
        self.assertContains(page, 'Transitions are created for you')
        self.assertContains(page, 'Publish')
        self.assertContains(page, 'Guided setup')
        self.assertContains(page, 'data-wf-open="wf-guided"')
        self.assertContains(page, 'Test this workflow')
        self.assertContains(page, 'Coverage')
        self.assertContains(page, 'Build workflow')

        reorder = self.client.post('/platform/workflows/', {
            'action': 'reorder_steps', 'workflow': str(self.wf.pk),
            'step_order': [str(self.s1.pk), str(self.s3.pk), str(self.s2.pk)],
        })
        self.assertEqual(reorder.status_code, 302)
        self.s2.refresh_from_db()
        self.s3.refresh_from_db()
        self.assertLess(self.s3.sort_order, self.s2.sort_order)

        # Restore a publishable path: Registration → Authenticate → Release.
        restore = self.client.post('/platform/workflows/', {
            'action': 'reorder_steps', 'workflow': str(self.wf.pk),
            'step_order': [str(self.s1.pk), str(self.s2.pk), str(self.s3.pk)],
        })
        self.assertEqual(restore.status_code, 302)

        update = self.client.post('/platform/workflows/', {
            'action': 'update_step', 'step': str(self.s1.pk), 'workflow': str(self.wf.pk),
            'step_name': 'Registration configured', 'department': 'Registration',
            'allowed_roles': ['Front Desk'], 'required_fields': ['collector'],
            'required_documents': ['REGISTRATION'], 'expected_tat_minutes': '45',
            'escalation_after_minutes': '90', 'escalation_roles': ['Platform Administrator'],
            'required_submitted': '1', 'required': 'on', 'instructions': 'Do the thing',
        })
        self.assertEqual(update.status_code, 302)
        self.s1.refresh_from_db()
        self.assertEqual(self.s1.department, 'Registration')
        self.assertIn('Front Desk', self.s1.allowed_roles)
        self.assertEqual(self.s1.expected_tat_minutes, 45)

        publish = self.client.post('/platform/workflows/', {
            'action': 'publish', 'workflow': str(self.wf.pk), 'notes': 'UI test publish',
        }, follow=True)
        self.assertEqual(publish.status_code, 200)
        self.wf.refresh_from_db()
        if self.wf.status != 'PUBLISHED':
            self.fail(f'Publish failed; status={self.wf.status}; body={publish.content.decode()[:1500]}')
        self.assertTrue(self.wf.is_active)

        group = ServiceGroup.objects.create(name='Builder Group', code='7')
        assign = self.client.post('/platform/workflows/', {
            'action': 'add_assignment', 'workflow': str(self.wf.pk),
            'workflow_code': 'BUILDER_TEST', 'service_group': str(group.pk), 'priority': '10',
        })
        self.assertEqual(assign.status_code, 302)
        self.assertTrue(WorkflowAssignment.objects.filter(workflow_code='BUILDER_TEST').exists())

        clone = self.client.post('/platform/workflows/', {
            'action': 'clone_version', 'workflow': str(self.wf.pk),
        })
        self.assertEqual(clone.status_code, 302)
        draft = WorkflowDefinition.objects.filter(code='BUILDER_TEST', status='DRAFT').order_by('-version').first()
        self.assertIsNotNone(draft)
        self.assertEqual(draft.version, 2)
