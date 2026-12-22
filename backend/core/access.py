"""Shared role and network checks used by the API and staff screens."""
from django.conf import settings
from django.core.exceptions import PermissionDenied as ScreenDenied
from rest_framework.exceptions import PermissionDenied

ACCOUNTS_ROLES = ('Accounts', 'Centre Administrator', 'Platform Administrator')
CASHIER_ROLES = ('Cashier',)
LAB_SCIENTIST_ROLES = ('Laboratory Scientist', 'Lab Manager')
LAB_MANAGER_ROLES = ('Lab Manager', 'Platform Administrator')
RADIOGRAPHER_ROLES = ('Radiographer', 'Radiologist', 'Platform Administrator')
RADIOLOGIST_ROLES = ('Radiologist', 'Platform Administrator')
PHLEBOTOMY_ROLES = ('Phlebotomist',)
OVERSIGHT_ROLES = ('Centre Administrator', 'Platform Administrator')
PLATFORM_ADMIN_GROUP = 'Platform Administrator'

# A staff screen and the roles that may open it. Several roles show the union of their screens.
WORKSPACE_ROLES = {
    'registration': ('Front Desk',),
    'accounts': ('Accounts', 'Cashier'),
    'phlebotomy': PHLEBOTOMY_ROLES,
    'laboratory': LAB_SCIENTIST_ROLES,
    'radiology': ('Radiographer', 'Radiologist'),
    'audit': ('Auditor',),
}
WORKSPACE_NAV = (
    ('registration', 'Patient registration', '/patients/register/', 'bi-person-vcard'),
    ('accounts', 'Accounts & receipts', '/accounts/', 'bi-receipt'),
    ('phlebotomy', 'Phlebotomy', '/phlebotomy/', 'bi-droplet-half'),
    ('laboratory', 'Laboratory', '/laboratory/', 'bi-droplet'),
    ('radiology', 'Radiology', '/radiology/', 'bi-radioactive'),
)


def client_ip(request):
    """Return the caller IP. Forwarded headers count only when the proxy flag is on."""
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '')
    if settings.AUDIT_TRUST_X_FORWARDED_FOR and forwarded:
        return forwarded.split(',')[0].strip() or None
    return request.META.get('REMOTE_ADDR') or None


def client_browser(request):
    return request.META.get('HTTP_USER_AGENT', '')[:255]


def can_set_part_paid_policy(user):
    """Platform administrators and centre administrators set the part-paid bench rule.

    Cashiers and other paypoint staff cannot change it for a patient or a centre.
    """
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    return user.groups.filter(name='Centre Administrator').exists()


def is_platform_admin(user):
    """Superusers and Platform Administrator group members may manage catalog setup."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name=PLATFORM_ADMIN_GROUP).exists()


def can_access_platform_controls(user):
    """Highly sensitive configuration hub — platform admins or explicit grant only."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    return user.has_perm('core.access_platform_controls')


def can_set_result_watermark(user):
    """Platform admin or explicit grant to change the unverified-result watermark text."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    return user.has_perm('core.set_result_water_mark')


def can_approve_discount(user):
    """Accountant privilege: approve/reject discount requests. Cashiers do not get this."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if user.has_perm('billing.approve_discount'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def is_accountant(user):
    """Full billing controls and financial reports (not the cashier paypoint alone)."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser:
        return True
    if user.has_perm('billing.approve_discount') or user.has_perm('billing.cancel_invoice') or user.has_perm('billing.reverse_payment'):
        return True
    if user.has_perm('billing.payment_refund') or user.has_perm('billing.bill_edit') or user.has_perm('billing.bill_modify'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def can_reprint_invoice(user):
    """Print or reprint an invoice sheet. Granted by privilege or Accounts roles."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('billing.reprint_invoice'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def can_modify_patient_data(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('patients.can_modify_patient_data'):
        return True
    return user.groups.filter(name__in=('Centre Administrator', 'Platform Administrator')).exists()


def can_change_referring_doctor(user):
    """Remap DEFAULT DOCTOR attributions to a real referring physician."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('referrals.change_referring_doctor'):
        return True
    return user.groups.filter(name__in=('Centre Administrator', 'Platform Administrator', 'Front Desk')).exists()


def can_manage_referral_doctors(user):
    """Onboard and update referring doctors without opening the rest of the catalog."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    return user.has_perm('referrals.manage_referral_doctors')


def can_view_daily_collections(user):
    """Daily sales totals for the person's centres. Does not open the cashier desk."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user) or is_accountant(user):
        return True
    return user.has_perm('billing.view_daily_collections')


def can_manage_referrals(user):
    """Enterprise referral workspace: directory, commission due, visits, payouts."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if is_accountant(user):
        return True
    if user.has_perm('referrals.approve_referral_settlement'):
        return True
    if user.has_perm('referrals.change_referring_doctor'):
        return True
    if user.has_perm('referrals.view_commissionledgerentry'):
        return True
    return user.groups.filter(name__in=('Centre Administrator', 'Auditor')).exists()


def can_approve_referral_settlement(user):
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('referrals.approve_referral_settlement'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def can_refund_payment(user):
    """Per-test cancel/refund — payment_refund or Accounts/oversight roles."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('billing.payment_refund') or user.has_perm('billing.issue_refund'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def can_edit_bill(user):
    """Remove/replace invoice lines — bill_edit or bill_modify."""
    if not user or not getattr(user, 'is_authenticated', False):
        return False
    if user.is_superuser or is_platform_admin(user):
        return True
    if user.has_perm('billing.bill_edit') or user.has_perm('billing.bill_modify'):
        return True
    return user.groups.filter(name__in=ACCOUNTS_ROLES).exists()


def staff_home_url_name(user):
    """Radiology staff open the worklist. Everyone else opens the operations dashboard."""
    if allowed_workspaces(user) == {'radiology'}:
        return 'radiology-workspace'
    return 'dashboard'


# Laboratory stage tabs. Granted via group roles and/or direct user permissions.
# Codename is laboratory.<code> (Django Permission on LabResult).
LAB_STAGE_PERMISSIONS = {
    'batch': 'laboratory.access_lab_batch',
    'receive': 'laboratory.access_lab_receive',
    'process': 'laboratory.access_lab_process',
    'entry': 'laboratory.access_lab_entry',
    'review': 'laboratory.access_lab_review',
    'auth': 'laboratory.access_lab_auth',
    'release': 'laboratory.access_lab_release',
    'overview': 'laboratory.access_lab_overview',
}

LAB_STAGE_LABELS = {
    'batch': 'Batch Generation',
    'receive': 'Batch Receiving',
    'process': 'Department Receiving',
    'entry': 'Result Entry',
    'review': 'First Review',
    'auth': 'Authenticate',
    'release': 'Release',
    'overview': 'Overview',
}

# Map desk POST actions to the Laboratory stage privilege they require.
# receive_desk is resolved from the posted stage (receive vs process) in lab_stage_for_action.
LAB_ACTION_STAGES = {
    'batch': 'batch',
    'dispatch': 'batch',
    'receive': 'receive',
    'start_processing': 'process',
    'complete_processing': 'process',
    'enter_result': 'entry',
    'enter_results': 'entry',
    'reject_entry': 'entry',
    'submit_review': 'entry',
    'review': 'review',
    'first_review': 'review',
    'reject_review': 'review',
    'hold_review': 'review',
    'clear_hold': 'review',
    'skip_review': 'review',
    'unskip_review': 'review',
    'save_review_notes': 'review',
    'authenticate': 'auth',
    'hold_authentication': 'auth',
    'clear_authentication_hold': 'auth',
    'skip_authentication': 'auth',
    'unskip_authentication': 'auth',
    'save_authentication_notes': 'auth',
    'release': 'release',
    'amend': 'overview',
    'apply_message': 'overview',
    'tat_pause': 'overview',
    'tat_resume': 'overview',
    'ack_escalation': 'overview',
}


def allowed_lab_stages(user):
    """Laboratory stage keys this person may open (group permissions ∪ user permissions)."""
    if not user or not getattr(user, 'is_authenticated', False):
        return set()
    if user.is_superuser or user.groups.filter(name__in=OVERSIGHT_ROLES).exists():
        return set(LAB_STAGE_PERMISSIONS.keys())
    return {
        stage for stage, perm in LAB_STAGE_PERMISSIONS.items()
        if user.has_perm(perm)
    }


def require_lab_stage(user, stage):
    """Deny a Laboratory stage tab or desk action outside the person's privileges."""
    stage = (stage or '').strip().lower()
    if stage in allowed_lab_stages(user):
        return
    label = LAB_STAGE_LABELS.get(stage, stage or 'that stage')
    raise ScreenDenied(f'You do not have access to Laboratory · {label}.')


def lab_stage_for_action(action, fallback_stage=''):
    """Resolve which Laboratory stage privilege a POST action needs."""
    action = (action or '').strip()
    fallback = (fallback_stage or '').strip().lower()
    # Shared Accept/Missing/Reject save — privilege follows the desk that posted it.
    if action == 'receive_desk':
        if fallback in ('receive', 'process'):
            return fallback
        return 'receive'
    if action in LAB_ACTION_STAGES:
        return LAB_ACTION_STAGES[action]
    return fallback


# Privileges that unlock a workspace for custom roles (in addition to named Groups).
WORKSPACE_PERMISSIONS = {
    'registration': (
        'patients.add_patient', 'patients.change_patient', 'patients.add_visit', 'patients.change_visit',
    ),
    'accounts': (
        'billing.view_invoice', 'billing.view_payment', 'billing.approve_discount', 'billing.cancel_invoice',
        'billing.reprint_invoice', 'billing.reverse_payment', 'billing.payment_refund', 'billing.issue_refund',
        'billing.bill_edit', 'billing.bill_modify',
    ),
    'phlebotomy': (
        'laboratory.add_sample', 'laboratory.change_sample', 'laboratory.view_sample',
    ),
    'laboratory': (
        'laboratory.view_labresult', 'laboratory.add_labresult', 'laboratory.change_labresult',
        'laboratory.authenticate_labresult', 'laboratory.release_labresult', 'laboratory.modify_lab_result',
        'laboratory.dispatch_lab_result',
        'laboratory.access_lab_batch', 'laboratory.access_lab_receive', 'laboratory.access_lab_process',
        'laboratory.access_lab_entry', 'laboratory.access_lab_review', 'laboratory.access_lab_auth',
        'laboratory.access_lab_release', 'laboratory.access_lab_overview',
    ),
    'radiology': (
        'radiology.perform_exam', 'radiology.finalize_report', 'radiology.release_report',
        'radiology.approve_result', 'radiology.authenticate_result', 'radiology.dispatch_result',
        'radiology.modify_result', 'radiology.override_report',
        'radiology.reassign_radiologist',
    ),
    'audit': (
        'core.view_auditevent',
    ),
}


def _has_any_perm(user, perms):
    return any(user.has_perm(code) for code in perms)


def allowed_workspaces(user):
    """Screens this person may open. Named roles, privileges, oversight, or superuser."""
    if not user or not getattr(user, 'is_authenticated', False):
        return set()
    if user.is_superuser or user.groups.filter(name__in=OVERSIGHT_ROLES).exists():
        return {key for key, _roles in WORKSPACE_ROLES.items()}
    names = set(user.groups.values_list('name', flat=True))
    allowed = {key for key, roles in WORKSPACE_ROLES.items() if names.intersection(roles)}
    for key, perms in WORKSPACE_PERMISSIONS.items():
        if key not in allowed and _has_any_perm(user, perms):
            allowed.add(key)
    return allowed


def require_workspace(user, *workspaces):
    """Stop a staff screen or department action that is outside the person's role."""
    if any(name in allowed_workspaces(user) for name in workspaces):
        return
    raise ScreenDenied('This workspace is outside your role.')


def require_any_role(user, roles, perm=None):
    """Allow superusers, a named staff group, or an explicitly granted permission."""
    if not user or not user.is_authenticated:
        raise PermissionDenied('Sign in is required.')
    if user.is_superuser:
        return
    if perm and user.has_perm(perm):
        return
    if user.groups.filter(name__in=tuple(roles)).exists():
        return
    names = ', '.join(roles)
    raise PermissionDenied(f'This action requires one of these roles: {names}.')
