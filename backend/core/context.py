"""Template values for the role-based staff navigation."""
from .access import (
    WORKSPACE_NAV, allowed_workspaces, can_access_platform_controls,
    can_change_referring_doctor, can_edit_bill, can_manage_referral_doctors, can_manage_referrals,
    can_modify_patient_data, can_refund_payment, can_set_part_paid_policy, can_view_daily_collections,
    is_accountant, is_platform_admin,
)
from .result_control import user_can_open_dispatch
from portals.support import user_can_handle_support, user_can_manage_support_types
from .organization import (
    idle_timeout_minutes, organization_legal_name, organization_short_name, organization_tagline,
)


def workspace_access(request):
    user = getattr(request, 'user', None)
    allowed = allowed_workspaces(user)
    authenticated = bool(user and getattr(user, 'is_authenticated', False))
    nav = [row for row in WORKSPACE_NAV if row[0] in allowed]
    reporting = authenticated and (
        user.is_superuser or user.groups.filter(name__in=('Radiologist', 'Platform Administrator')).exists()
    )
    if reporting and 'radiology' in allowed:
        built = []
        for row in nav:
            built.append(row)
            if row[0] == 'radiology':
                built.append(('templates', 'Templates', '/radiology/templates/', 'bi-file-medical'))
        nav = built
    can_dispatch = authenticated and user_can_open_dispatch(user)
    can_support = authenticated and user_can_handle_support(user)
    platform_admin = authenticated and is_platform_admin(user)
    accountant = authenticated and is_accountant(user)
    show_consumables = authenticated and (
        'laboratory' in allowed or 'radiology' in allowed
        or user.is_superuser or platform_admin
        or user.groups.filter(name__in=('Centre Administrator', 'Lab Manager')).exists()
    )
    if can_dispatch or can_support or show_consumables:
        nav = list(nav)
    if show_consumables:
        nav.append(('inventory', 'Consumables', '/inventory/', 'bi-box-seam'))
    show_pending = authenticated and (
        user.is_superuser or platform_admin or accountant
        or user.groups.filter(name__in=('Centre Administrator', 'Auditor')).exists()
    )
    if show_pending:
        nav = list(nav)
        nav.append(('pending', 'Pending results', '/reporting/pending/', 'bi-clipboard2-pulse'))
    if can_dispatch:
        nav.append(('dispatch', 'Result dispatch', '/results/dispatch/', 'bi-send'))
    if can_support:
        nav.append(('support', 'Patient support', '/support/', 'bi-life-preserver'))
    labels = [label for _key, label, _url, _icon in nav]
    if 'audit' in allowed:
        labels.append('Audit')
    if not labels:
        title = 'No workspace assigned'
    elif len(labels) == 1:
        title = labels[0]
    else:
        title = 'Your workspaces'
    active_centre = None
    if authenticated:
        from .models import UserCentreAccess
        access = (
            UserCentreAccess.objects.filter(user=user, is_default=True, centre__is_active=True)
            .select_related('centre').first()
            or UserCentreAccess.objects.filter(user=user, can_view=True, centre__is_active=True)
            .select_related('centre').order_by('centre__name').first()
        )
        if access:
            active_centre = access.centre
    short = organization_short_name()
    legal = organization_legal_name()
    return {
        'home_url': '/radiology/' if allowed == {'radiology'} else '/',
        'active_centre': active_centre,
        'allowed_workspaces': allowed,
        'workspace_nav': nav,
        'workspace_title': title,
        'is_platform_admin': platform_admin,
        'is_accountant': accountant,
        'can_modify_patient_data': authenticated and can_modify_patient_data(user),
        'can_change_referring_doctor': authenticated and can_change_referring_doctor(user),
        'can_manage_referrals': authenticated and can_manage_referrals(user),
        'can_manage_referral_doctors': authenticated and can_manage_referral_doctors(user),
        'can_view_daily_sales': authenticated and can_view_daily_collections(user) and not accountant,
        'can_refund_payment': authenticated and can_refund_payment(user),
        'can_edit_bill': authenticated and can_edit_bill(user),
        'can_access_platform_controls': authenticated and can_access_platform_controls(user),
        'can_set_part_paid_policy': authenticated and can_set_part_paid_policy(user),
        'can_dispatch_results': can_dispatch,
        'can_patient_support': can_support,
        'can_manage_support_types': authenticated and user_can_manage_support_types(user),
        'org_legal_name': legal,
        'org_short_name': short,
        'org_tagline': organization_tagline(),
        'client_business_name': legal,
        'idle_timeout_minutes': idle_timeout_minutes() if authenticated else 0,
    }
