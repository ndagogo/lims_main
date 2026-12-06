from django.core.exceptions import ValidationError
from django.test import TestCase

from workflows.models import WorkflowDefinition, WorkflowStep, WorkflowTransition
from workflows.services import (
    publish_workflow, sync_linear_transitions, validate_workflow_definition,
)


class WorkflowLinearSyncTests(TestCase):
    def test_sync_builds_adjacent_actions_and_payment_shortcut(self):
        wf = WorkflowDefinition.objects.create(
            code='SYNC_TEST', name='Sync test', version=1, status='DRAFT', is_active=False,
        )
        ordered = WorkflowStep.objects.create(workflow=wf, code='ORDERED', name='Registration', sort_order=10)
        WorkflowStep.objects.create(workflow=wf, code='PAYMENT_CLEARED', name='Payment', sort_order=20)
        collected = WorkflowStep.objects.create(workflow=wf, code='COLLECTED', name='Collection', sort_order=30)
        WorkflowStep.objects.create(workflow=wf, code='AUTHENTICATED', name='Authenticate', sort_order=40)
        WorkflowStep.objects.create(workflow=wf, code='RELEASED', name='Release', sort_order=50)

        created = sync_linear_transitions(wf)
        self.assertGreaterEqual(created, 4)
        self.assertTrue(
            WorkflowTransition.objects.filter(
                workflow=wf, from_step=ordered, to_step=collected, action='collect',
            ).exists()
        )
        self.assertEqual(
            WorkflowTransition.objects.get(
                workflow=wf, from_step__code='AUTHENTICATED', to_step__code='RELEASED',
            ).action,
            'release',
        )
        wf.refresh_from_db()
        self.assertEqual(wf.expected_tat_minutes, 0)

    def test_skip_allowed_creates_skip_edge(self):
        wf = WorkflowDefinition.objects.create(
            code='SKIP_TEST', name='Skip test', version=1, status='DRAFT', is_active=False,
        )
        WorkflowStep.objects.create(workflow=wf, code='BATCHED', name='Batching', sort_order=10)
        WorkflowStep.objects.create(
            workflow=wf, code='RECEIVED', name='Dept receiving', sort_order=20, skip_allowed=True,
        )
        WorkflowStep.objects.create(workflow=wf, code='CYTO_PENDING', name='Cyto pending', sort_order=30)
        sync_linear_transitions(wf)
        self.assertTrue(
            WorkflowTransition.objects.filter(
                workflow=wf, from_step__code='BATCHED', to_step__code='CYTO_PENDING', action='skip_receive',
            ).exists()
        )

    def test_validate_blocks_release_before_authenticate(self):
        wf = WorkflowDefinition.objects.create(
            code='BAD_ORDER', name='Bad order', version=1, status='DRAFT', is_active=False,
        )
        WorkflowStep.objects.create(workflow=wf, code='ORDERED', name='Registration', sort_order=10)
        WorkflowStep.objects.create(
            workflow=wf, code='RELEASED', name='Release', sort_order=20, allowed_roles=['Lab Manager'],
        )
        WorkflowStep.objects.create(
            workflow=wf, code='AUTHENTICATED', name='Authenticate', sort_order=30, allowed_roles=['Pathologist'],
        )
        sync_linear_transitions(wf)
        errors = [row['message'] for row in validate_workflow_definition(wf) if row['level'] == 'error']
        self.assertTrue(any('Release comes before Authenticate' in msg for msg in errors))
        with self.assertRaises(ValidationError):
            publish_workflow(wf)

    def test_validate_requires_processing_between_receive_and_entry(self):
        wf = WorkflowDefinition.objects.create(
            code='SKIP_PROC', name='Skip processing', version=1, status='DRAFT', is_active=False,
        )
        for code, name, order, roles in (
            ('ORDERED', 'Registration', 10, []),
            ('RECEIVED', 'Dept receiving', 20, []),
            ('RESULT_ENTRY', 'Result entry', 30, []),
            ('AUTHENTICATED', 'Authenticate', 40, ['Lab Manager']),
            ('RELEASED', 'Release', 50, ['Lab Manager']),
        ):
            WorkflowStep.objects.create(
                workflow=wf, code=code, name=name, sort_order=order, allowed_roles=roles,
            )
        sync_linear_transitions(wf)
        errors = [row['message'] for row in validate_workflow_definition(wf) if row['level'] == 'error']
        self.assertTrue(any('Sample processing' in msg for msg in errors))
        with self.assertRaises(ValidationError):
            publish_workflow(wf)

        WorkflowStep.objects.create(
            workflow=wf, code='PROCESSING', name='Sample processing', sort_order=25,
            sample_status='PROCESSING',
        )
        sync_linear_transitions(wf)
        errors = [row['message'] for row in validate_workflow_definition(wf) if row['level'] == 'error']
        self.assertFalse(any('Sample processing' in msg for msg in errors))
