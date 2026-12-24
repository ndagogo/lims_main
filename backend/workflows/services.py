"""Bind and enforce versioned workflow templates on lab orders."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from workflows.models import (
    OrderWorkflowEvent, OrderWorkflowInstance, WorkflowAssignment, WorkflowDefinition,
    WorkflowStep, WorkflowTransition,
)


TEMPLATE_CODES = {
    'NORMAL': 'Normal laboratory',
    'MICROBIOLOGY': 'Microbiology',
    'CYTOLOGY': 'Cytology',
    'HISTOLOGY': 'Histology',
}

RELEASE_READY_STEPS = {'AUTHENTICATED', 'READY_TO_RELEASE', 'RELEASED', 'COMPLETED'}


def pick_template_code(test):
    """Fallback heuristic when no WorkflowAssignment matches."""
    assignment = resolve_assignment(test)
    if assignment:
        return assignment.workflow_code
    preferred = (getattr(test, 'default_workflow_code', '') or '').strip().upper()
    if preferred:
        return preferred
    dept = (getattr(test, 'department', '') or '').upper()
    name = (getattr(test, 'name', '') or '').upper()
    group = (getattr(getattr(test, 'service_group', None), 'name', '') or '').upper()
    blob = f'{dept} {name} {group}'
    if 'MICRO' in blob or 'CULTURE' in blob:
        return 'MICROBIOLOGY'
    if 'CYTO' in blob:
        return 'CYTOLOGY'
    if 'HISTO' in blob or 'BIOPSY' in blob:
        return 'HISTOLOGY'
    return 'NORMAL'


def resolve_assignment(test):
    qs = WorkflowAssignment.objects.filter(is_active=True).filter(
        Q(test_id=test.pk) | Q(test__isnull=True, service_group_id=getattr(test, 'service_group_id', None))
    ).order_by('priority', 'workflow_code')
    # Prefer exact test match over service-group match.
    exact = qs.filter(test_id=test.pk).first()
    if exact:
        return exact
    return qs.filter(test__isnull=True).first()


def active_workflow(code):
    return (
        WorkflowDefinition.objects.filter(code=code, status='PUBLISHED', is_active=True)
        .order_by('-version')
        .first()
    )


def published_workflows():
    """One active published version per workflow code, for catalogue mapping."""
    chosen = []
    seen = set()
    rows = WorkflowDefinition.objects.filter(status='PUBLISHED', is_active=True).order_by('name', 'code', '-version')
    for row in rows:
        if row.code in seen:
            continue
        seen.add(row.code)
        chosen.append(row)
    return chosen


def require_published_workflow(code):
    """Return a published workflow code. Required once any workflow is published."""
    cleaned = (code or '').strip().upper().replace(' ', '_')
    options = published_workflows()
    if not cleaned:
        if options:
            raise ValidationError(
                'Choose a published workflow. Each test and investigation must be mapped to one.'
            )
        return ''
    if not any(row.code == cleaned for row in options):
        if WorkflowDefinition.objects.filter(code=cleaned).exists():
            raise ValidationError(
                f'Workflow {cleaned} is not the active published version. Publish it, then map the item.'
            )
        raise ValidationError('Choose a workflow from the published list.')
    return cleaned


def bind_catalog_workflow(code, *, test=None, procedure=None):
    """Record the catalogue mapping. Test-level and procedure-level assignments win over a service group."""
    cleaned = require_published_workflow(code)
    if test is not None:
        if test.default_workflow_code != cleaned:
            test.default_workflow_code = cleaned
            test.save(update_fields=['default_workflow_code', 'updated_at'])
        if cleaned:
            WorkflowAssignment.objects.filter(test=test).exclude(workflow_code=cleaned).update(is_active=False)
            row = WorkflowAssignment.objects.filter(test=test, workflow_code=cleaned).order_by('priority').first()
            if row is None:
                WorkflowAssignment.objects.create(
                    test=test, workflow_code=cleaned, priority=10, is_active=True,
                )
            else:
                row.is_active = True
                row.priority = min(row.priority or 10, 10)
                row.procedure = None
                row.service_group = None
                row.save(update_fields=['is_active', 'priority', 'procedure', 'service_group', 'updated_at'])
    if procedure is not None:
        if procedure.default_workflow_code != cleaned:
            procedure.default_workflow_code = cleaned
            procedure.save(update_fields=['default_workflow_code', 'updated_at'])
        if cleaned:
            WorkflowAssignment.objects.filter(procedure=procedure).exclude(workflow_code=cleaned).update(is_active=False)
            row = WorkflowAssignment.objects.filter(procedure=procedure, workflow_code=cleaned).order_by('priority').first()
            if row is None:
                WorkflowAssignment.objects.create(
                    procedure=procedure, workflow_code=cleaned, priority=10, is_active=True,
                )
            else:
                row.is_active = True
                row.priority = min(row.priority or 10, 10)
                row.test = None
                row.service_group = None
                row.save(update_fields=['is_active', 'priority', 'test', 'service_group', 'updated_at'])
    return cleaned


def bind_workflow(lab_order):
    """Attach the active published workflow version. Never rewrite an existing binding."""
    existing = OrderWorkflowInstance.objects.filter(lab_order=lab_order).select_related(
        'current_step', 'workflow',
    ).first()
    if existing:
        return existing
    code = pick_template_code(lab_order.test)
    workflow = active_workflow(code) or active_workflow('NORMAL')
    if not workflow:
        return None
    first = workflow.steps.order_by('sort_order').first()
    if not first:
        return None
    return OrderWorkflowInstance.objects.create(
        lab_order=lab_order,
        workflow=workflow,
        current_step=first,
        bound_version=workflow.version,
        bound_code=workflow.code,
    )


def _user_role_names(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return set()
    if user.is_superuser:
        return {'*'}
    return set(user.groups.values_list('name', flat=True))


def _invoice_paid(visit):
    invoices = list(visit.invoices.exclude(status='CANCELLED'))
    if not invoices:
        return False
    accepted = {'PAID'}
    if visit.centre.allow_part_paid_processing:
        accepted.add('PART_PAID')
    return all(inv.status in accepted for inv in invoices)


def _has_document(visit, doc_type):
    from core.patient_forms import visit_patient_form_ok
    return visit_patient_form_ok(visit, doc_type)


def _evaluate_condition(condition, lab_order, payload):
    if not condition:
        return True
    visit = lab_order.visit
    if condition.get('require_paid') and not _invoice_paid(visit):
        raise ValidationError('Payment confirmation or approved credit is required before this step.')
    doc = condition.get('require_document')
    if doc and not _has_document(visit, doc):
        raise ValidationError(f'Document type {doc} is required before this transition.')
    # Payload-supplied flags for optional skips configured by leadership.
    for key, expected in condition.items():
        if key.startswith('require_') and key not in ('require_paid', 'require_document'):
            field = key[len('require_'):]
            if not payload.get(field):
                raise ValidationError(f'Field "{field}" is required for this transition.')
        if key.startswith('flag_') and payload.get(key) != expected:
            raise ValidationError(f'Transition condition {key} was not satisfied.')
    return True


def assert_transition(lab_order, action, *, user=None, payload=None, note='', enforce=True):
    """
    Server-side state machine. Raises ValidationError / PermissionDenied when blocked.
    When enforce=False and no instance exists, no-op (legacy orders without binding).
    """
    payload = payload or {}
    instance = getattr(lab_order, 'workflow_instance', None)
    if instance is None:
        instance = OrderWorkflowInstance.objects.filter(lab_order=lab_order).select_related(
            'current_step', 'workflow',
        ).first()
    if instance is None:
        if enforce:
            # Bind lazily so older orders still enter the engine once templates exist.
            instance = bind_workflow(lab_order)
        if instance is None:
            return None
    if instance.completed:
        from core.result_control import reopen_completed_workflow_for_modification
        instance = reopen_completed_workflow_for_modification(lab_order, user=user) or instance
        instance.refresh_from_db()
        if instance.completed:
            raise ValidationError('This order workflow is already completed.')

    transition = WorkflowTransition.objects.filter(
        workflow=instance.workflow,
        from_step=instance.current_step,
        action=action,
    ).select_related('to_step', 'from_step').first()
    if not transition:
        hint = ''
        if action == 'start' and instance.current_step.code == 'RECEIVED':
            hint = (
                ' Add a Sample processing step after Dept receiving and publish that version. '
                'Accept at Department Receiving starts processing automatically.'
            )
        elif action == 'enter_result' and instance.current_step.code == 'RECEIVED':
            hint = (
                ' Accept the sample at Department Receiving first (Accept starts processing). '
                'Add Sample processing between Dept receiving and Result entry if missing.'
            )
        raise ValidationError(
            f'Workflow {instance.workflow.code} v{instance.workflow.version} does not allow '
            f'"{action}" from step "{instance.current_step.name}" ({instance.current_step.code}).'
            f'{hint}'
        )

    step = instance.current_step
    roles = set(step.allowed_roles or [])
    if roles and user is not None:
        names = _user_role_names(user)
        if '*' not in names and not names.intersection(roles):
            raise PermissionDenied(
                f'Step "{step.name}" requires one of these roles: {", ".join(sorted(roles))}.'
            )

    if transition.require_fields_complete:
        missing = [f for f in (step.required_fields or []) if not payload.get(f)]
        if missing:
            raise ValidationError(f'Required fields missing for this step: {", ".join(missing)}.')

    for doc in (step.required_documents or []):
        if not _has_document(lab_order.visit, doc):
            raise ValidationError(f'Document "{doc}" is required before leaving step {step.name}.')

    _evaluate_condition(transition.condition or {}, lab_order, payload)

    # Mandatory preceding steps: cannot jump to authenticate/release without completing required path.
    # Enforced by only allowing configured transitions — no free jumps.

    with transaction.atomic():
        from_step = instance.current_step
        instance.current_step = transition.to_step
        if transition.to_step.code in RELEASE_READY_STEPS | {'RELEASED'}:
            if transition.to_step.code in ('RELEASED', 'COMPLETED'):
                instance.completed = True
                instance.completed_at = timezone.now()
        instance.save(update_fields=['current_step', 'completed', 'completed_at', 'updated_at'])
        OrderWorkflowEvent.objects.create(
            instance=instance,
            from_step=from_step,
            to_step=transition.to_step,
            action=action,
            actor=user if getattr(user, 'is_authenticated', False) else None,
            note=note or '',
            detail={'payload_keys': sorted(payload.keys()), 'workflow_version': instance.bound_version},
        )
    return instance


def reopen_lab_workflow(lab_order, *, step_code, user=None, note=''):
    """Move a completed or later-step order back so a modified result can run again."""
    instance = OrderWorkflowInstance.objects.filter(lab_order=lab_order).select_related(
        'current_step', 'workflow',
    ).first()
    if instance is None:
        return None
    target = WorkflowStep.objects.filter(workflow=instance.workflow, code=step_code).first()
    if target is None:
        target = WorkflowStep.objects.filter(workflow=instance.workflow, code='RESULT_ENTRY').first()
    if target is None:
        return instance
    if instance.current_step_id != target.pk or instance.completed:
        OrderWorkflowEvent.objects.create(
            instance=instance,
            from_step=instance.current_step,
            to_step=target,
            action='modify_reopen',
            actor=user if getattr(user, 'is_authenticated', False) else None,
            note=(note or 'Returned for modification')[:500],
            detail={'workflow_version': instance.bound_version, 'step': target.code},
        )
        instance.current_step = target
    instance.completed = False
    instance.completed_at = None
    instance.save(update_fields=['current_step', 'completed', 'completed_at', 'updated_at'])
    return instance


def workflow_blocks_release(visit, *, exclude_lab_order_id=None):
    """Return a message when any open visit order (optionally excluding one) is not release-ready."""
    blockers = workflow_release_blockers(visit, exclude_lab_order_id=exclude_lab_order_id)
    return blockers[0] if blockers else None


def workflow_release_blockers(visit, *, exclude_lab_order_id=None):
    """List unfinished sibling (or all) lab orders that still block visit-wide release."""
    open_instances = OrderWorkflowInstance.objects.filter(
        lab_order__visit=visit, completed=False,
    ).select_related('current_step', 'lab_order', 'lab_order__test')
    if exclude_lab_order_id is not None:
        open_instances = open_instances.exclude(lab_order_id=exclude_lab_order_id)
    blockers = []
    for row in open_instances:
        if row.current_step.code not in RELEASE_READY_STEPS:
            code = row.lab_order.test.code if row.lab_order_id else row.lab_order_id
            blockers.append(
                f'Order {code} is still at workflow step {row.current_step.name}.'
            )
    return blockers


# Destination step code → (action, label) for the linear path the builder generates.
DEFAULT_ACTION_BY_TO = {
    'PAYMENT_CLEARED': ('confirm_payment', 'Confirm payment'),
    'COLLECTED': ('collect', 'Collect sample'),
    'BATCHED': ('batch', 'Add to batch'),
    'RECEIVED': ('receive', 'Department receive'),
    'PROCESSING': ('start', 'Accept / start processing'),
    'CULTURE': ('start', 'Start culture'),
    'INCUBATION': ('incubate', 'Begin incubation'),
    'CYTO_PENDING': ('to_pending', 'Cytology pending'),
    'CYTO_PROCESSING': ('start', 'Start cytology processing'),
    'ACCESSIONING': ('accession', 'Accession'),
    'GROSSING': ('gross', 'Grossing'),
    'EMBEDDING': ('embed', 'Embedding / sectioning'),
    'MICROSCOPY': ('microscopy', 'Microscopy'),
    'RESULT_ENTRY': ('enter_result', 'Enter results'),
    'REVIEW': ('submit', 'Submit for review'),
    'UNDER_REVIEW': ('submit', 'Submit for review'),
    'AUTHENTICATED': ('authenticate', 'Authenticate'),
    'RELEASED': ('release', 'Release'),
    'COMPLETED': ('complete', 'Complete'),
}

COMPLIANCE_STEP_CODES = frozenset({'AUTHENTICATED', 'RELEASED'})
# Steps that cover processing after department Accept (clock starts on Accept).
PROCESSING_STEP_CODES = frozenset({
    'PROCESSING', 'CULTURE', 'INCUBATION', 'CYTO_PENDING', 'CYTO_PROCESSING',
    'GROSSING', 'EMBEDDING', 'MICROSCOPY',
})


def action_for_step(step):
    action, label = DEFAULT_ACTION_BY_TO.get(step.code, ('advance', f'Advance to {step.name}'))
    return action, label


def _is_processing_step(step):
    return step.code in PROCESSING_STEP_CODES or (step.sample_status or '') == 'PROCESSING'


def refresh_expected_tat(workflow):
    """Overall TAT is the sum of step times — clients should not type it by hand."""
    total = sum((step.expected_tat_minutes or 0) for step in workflow.steps.all())
    if workflow.expected_tat_minutes != total:
        workflow.expected_tat_minutes = total
        workflow.save(update_fields=['expected_tat_minutes', 'updated_at'])
    return workflow.expected_tat_minutes


def sync_linear_transitions(workflow):
    """Rebuild server transitions from the ordered step list.

    Clients edit steps only. The engine still enforces WorkflowTransition rows.
    Preserves payment shortcuts and skip edges implied by skip_allowed.
    """
    steps = list(workflow.steps.order_by('sort_order', 'code'))
    with transaction.atomic():
        workflow.transitions.all().delete()
        if len(steps) < 2:
            refresh_expected_tat(workflow)
            return 0

        created = 0
        by_code = {step.code: step for step in steps}

        def add(frm, to, action, label, condition=None):
            nonlocal created
            WorkflowTransition.objects.create(
                workflow=workflow,
                from_step=frm,
                to_step=to,
                action=action,
                label=label,
                condition=condition or {},
                require_fields_complete=True,
            )
            created += 1

        for index, to_step in enumerate(steps[1:], start=1):
            from_step = steps[index - 1]
            action, label = action_for_step(to_step)
            condition = {}
            if from_step.code == 'ORDERED' and to_step.code == 'PAYMENT_CLEARED':
                condition = {'require_paid': True}
            add(from_step, to_step, action, label, condition)

        # Payment shortcut used by the lab collect API (ORDERED → COLLECTED).
        ordered = by_code.get('ORDERED')
        collected = by_code.get('COLLECTED')
        if ordered and collected:
            exists = workflow.transitions.filter(
                from_step=ordered, to_step=collected, action='collect',
            ).exists()
            if not exists:
                add(
                    ordered, collected, 'collect', 'Collect (payment cleared)',
                    {'require_paid': True},
                )

        # Skip arcs: previous → next around a skippable middle step.
        for index, step in enumerate(steps):
            if not step.skip_allowed or index == 0 or index >= len(steps) - 1:
                continue
            prev_step, next_step = steps[index - 1], steps[index + 1]
            skip_action = 'skip_receive' if step.code == 'RECEIVED' else f'skip_{step.code.lower()}'
            add(
                prev_step, next_step, skip_action,
                f'Skip {step.name}',
                {'flag_skip_receive': True} if step.code == 'RECEIVED' else {'flag_skip': True},
            )

        refresh_expected_tat(workflow)
        return created


def validate_workflow_definition(workflow):
    """Plain-language checks before publish. Returns [{'level','message'}, ...]."""
    steps = list(workflow.steps.order_by('sort_order', 'code'))
    issues = []
    if not steps:
        issues.append({'level': 'error', 'message': 'Add at least one step.'})
        return issues

    codes = [step.code for step in steps]
    names = [step.name for step in steps]
    if codes[0] != 'ORDERED':
        issues.append({
            'level': 'error',
            'message': 'The first step should be Registration (ORDERED), where a new order starts.',
        })
    if 'AUTHENTICATED' not in codes:
        issues.append({'level': 'error', 'message': 'No Authenticate step. Results can’t be signed off.'})
    if 'RELEASED' not in codes:
        issues.append({'level': 'error', 'message': 'No Release step. Results can’t reach the patient.'})

    try:
        auth_i = codes.index('AUTHENTICATED')
        rel_i = codes.index('RELEASED')
        if rel_i < auth_i:
            issues.append({
                'level': 'error',
                'message': 'Release comes before Authenticate. Move Release after it.',
            })
        if rel_i < len(codes) - 1:
            issues.append({
                'level': 'error',
                'message': f'“{names[-1]}” comes after Release. Nothing should follow the final step.',
            })
    except ValueError:
        pass

    seen = {}
    for step in steps:
        if step.code in seen:
            issues.append({
                'level': 'error',
                'message': f'“{step.name}” appears twice. Remove the duplicate.',
            })
        seen[step.code] = step
        if step.code in COMPLIANCE_STEP_CODES and not (step.allowed_roles or []):
            issues.append({
                'level': 'error',
                'message': f'{step.name} needs at least one role allowed to act.',
            })
        if (
            step.escalation_after_minutes
            and step.expected_tat_minutes
            and step.escalation_after_minutes < step.expected_tat_minutes
        ):
            issues.append({
                'level': 'warning',
                'message': f'{step.name}: escalation is earlier than the step time.',
            })
        if step.code == 'RESULT_ENTRY' and 'narrative_or_values' not in (step.required_fields or []):
            issues.append({
                'level': 'warning',
                'message': 'Result entry doesn’t require a result value or narrative.',
            })

    if 'RECEIVED' in seen and 'RESULT_ENTRY' in seen:
        recv_i = codes.index('RECEIVED')
        entry_i = codes.index('RESULT_ENTRY')
        between = steps[recv_i + 1:entry_i]
        if entry_i <= recv_i:
            issues.append({
                'level': 'error',
                'message': 'Result entry must come after Dept receiving.',
            })
        elif not any(_is_processing_step(step) for step in between):
            issues.append({
                'level': 'error',
                'message': (
                    'Add “Sample processing” between Dept receiving and Result entry. '
                    'Accept at Department Receiving starts processing before results can be entered.'
                ),
            })

    auth = seen.get('AUTHENTICATED')
    release = seen.get('RELEASED')
    if auth and release:
        shared = set(auth.allowed_roles or []) & set(release.allowed_roles or [])
        if shared:
            issues.append({
                'level': 'warning',
                'message': 'Authenticate and Release share a role. Prefer different people for release.',
            })

    if len(steps) >= 2 and not workflow.transitions.exists():
        issues.append({
            'level': 'error',
            'message': 'Transitions are missing. Save the step order so the path can be generated.',
        })
    return issues


def rematch_open_instances_to_workflow(workflow):
    """Move open orders on older versions of the same code onto this published version.

    Matches by step code so a RECEIVED sample stays at Dept receiving on the new graph.
    """
    by_code = {step.code: step for step in workflow.steps.all()}
    if not by_code:
        return 0
    opens = (
        OrderWorkflowInstance.objects
        .filter(workflow__code=workflow.code, completed=False)
        .exclude(workflow_id=workflow.pk)
        .select_related('current_step')
    )
    moved = 0
    for instance in opens:
        new_step = by_code.get(instance.current_step.code)
        if new_step is None:
            continue
        instance.workflow = workflow
        instance.current_step = new_step
        instance.bound_version = workflow.version
        instance.save(update_fields=['workflow', 'current_step', 'bound_version', 'updated_at'])
        moved += 1
    return moved


def publish_workflow(workflow, user=None, notes=''):
    """Publish a draft version and retire other active versions of the same code."""
    if workflow.status == 'PUBLISHED' and workflow.is_active:
        return workflow
    sync_linear_transitions(workflow)
    errors = [row for row in validate_workflow_definition(workflow) if row['level'] == 'error']
    if errors:
        raise ValidationError(errors[0]['message'])
    if not workflow.steps.exists():
        raise ValidationError('Add at least one step before publishing.')
    if not workflow.transitions.exists():
        raise ValidationError('Add at least one transition before publishing.')
    with transaction.atomic():
        WorkflowDefinition.objects.filter(code=workflow.code, is_active=True).exclude(pk=workflow.pk).update(
            is_active=False, status='RETIRED',
        )
        workflow.status = 'PUBLISHED'
        workflow.is_active = True
        workflow.published_at = timezone.now()
        workflow.published_by = user if getattr(user, 'is_authenticated', False) else None
        if notes:
            workflow.notes = notes
        workflow.save()
        rematch_open_instances_to_workflow(workflow)
    return workflow


def clone_workflow_version(source, user=None):
    """Create a new DRAFT version copied from a published/retired definition (for safe edits)."""
    next_version = (
        WorkflowDefinition.objects.filter(code=source.code).order_by('-version').first().version + 1
    )
    with transaction.atomic():
        clone = WorkflowDefinition.objects.create(
            code=source.code,
            name=source.name,
            version=next_version,
            status='DRAFT',
            is_active=False,
            description=source.description,
            expected_tat_minutes=source.expected_tat_minutes,
            notes=f'Cloned from v{source.version} for editing.',
        )
        step_map = {}
        for step in source.steps.order_by('sort_order'):
            step_map[step.pk] = WorkflowStep.objects.create(
                workflow=clone,
                code=step.code,
                name=step.name,
                sort_order=step.sort_order,
                sample_status=step.sample_status,
                result_status=step.result_status,
                required=step.required,
                department=step.department,
                allowed_roles=list(step.allowed_roles or []),
                required_fields=list(step.required_fields or []),
                required_documents=list(step.required_documents or []),
                expected_tat_minutes=step.expected_tat_minutes,
                escalation_after_minutes=step.escalation_after_minutes,
                escalation_roles=list(step.escalation_roles or []),
                instructions=step.instructions,
                skip_allowed=step.skip_allowed,
            )
        for tr in source.transitions.select_related('from_step', 'to_step'):
            WorkflowTransition.objects.create(
                workflow=clone,
                from_step=step_map[tr.from_step_id],
                to_step=step_map[tr.to_step_id],
                action=tr.action,
                label=tr.label,
                condition=dict(tr.condition or {}),
                require_fields_complete=tr.require_fields_complete,
            )
    return clone


def preview_workflow(workflow):
    """Ordered steps + transition graph for the builder preview panel."""
    steps = list(workflow.steps.order_by('sort_order'))
    transitions = [
        {
            'from': tr.from_step.code,
            'to': tr.to_step.code,
            'action': tr.action,
            'label': tr.label or tr.action,
            'condition': tr.condition or {},
        }
        for tr in workflow.transitions.select_related('from_step', 'to_step')
    ]
    return {
        'code': workflow.code,
        'name': workflow.name,
        'version': workflow.version,
        'status': workflow.status,
        'expected_tat_minutes': workflow.expected_tat_minutes,
        'steps': [
            {
                'code': s.code,
                'name': s.name,
                'sort_order': s.sort_order,
                'department': s.department,
                'allowed_roles': s.allowed_roles,
                'required': s.required,
                'required_fields': s.required_fields,
                'required_documents': s.required_documents,
                'expected_tat_minutes': s.expected_tat_minutes,
                'escalation_after_minutes': s.escalation_after_minutes,
                'skip_allowed': s.skip_allowed,
            }
            for s in steps
        ],
        'transitions': transitions,
    }
