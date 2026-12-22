"""Department desks for histopathology, cytopathology, and microbiology.

These lists do not change the chemistry worklists. A test appears here only when
its discipline is set to that department. GENERAL stays on the existing path.
"""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import render

from core.access import require_workspace
from laboratory.api import scoped_samples
from laboratory.profiles import DESK_DISCIPLINES

DESK_ACCESS = (
    ('histopathology', 'allow_histopathology', 'Histopathology'),
    ('cytopathology', 'allow_cytopathology', 'Cytopathology'),
    ('microbiology', 'allow_microbiology', 'Microbiology'),
)


def centres_in_scope(user):
    from core.models import Centre
    if getattr(user, 'is_superuser', False):
        return Centre.objects.filter(is_active=True)
    return Centre.objects.filter(
        is_active=True,
        user_access__user=user,
        user_access__can_view=True,
    ).distinct()


def enabled_discipline_desks(user):
    """Desks this person can open because at least one of their centres allows it."""
    centres = centres_in_scope(user)
    enabled = []
    for slug, field, label in DESK_ACCESS:
        if centres.filter(**{field: True}).exists():
            enabled.append({'slug': slug, 'label': label, 'field': field})
    return enabled

STAGES = (
    ('accession', 'Accession', ('COLLECTED', 'BATCHED', 'RECEIVED')),
    ('grossing', 'Grossing', ('PROCESSING',)),
    ('entry', 'Result entry', ('RESULT_ENTERED',)),
    ('verification', 'Verification', ('UNDER_REVIEW', 'AUTHENTICATED')),
    ('dispatch', 'Report dispatch', ('RELEASED',)),
)


@login_required
def discipline_desk(request, discipline):
    require_workspace(request.user, 'laboratory')
    slug = (discipline or '').lower()
    code = DESK_DISCIPLINES.get(slug)
    desk = next((row for row in enabled_discipline_desks(request.user) if row['slug'] == slug), None)
    if not code or desk is None:
        raise Http404('Unknown department desk.')
    samples = scoped_samples(request.user).filter(
        order__test__discipline=code, **{f'centre__{desk["field"]}': True},
    )
    counts = []
    for key, label, statuses in STAGES:
        counts.append({'key': key, 'label': label, 'count': samples.filter(status__in=statuses).count()})
    stage = (request.GET.get('stage') or 'accession').lower()
    chosen = next((item for item in STAGES if item[0] == stage), STAGES[0])
    rows = (
        samples.filter(status__in=chosen[2])
        .select_related('order__test', 'order__visit__patient', 'centre')
        .order_by('-updated_at')[:100]
    )
    return render(request, 'laboratory/discipline_desk.html', {
        'desk_code': code,
        'desk_title': code.replace('_', ' ').title(),
        'counts': counts,
        'active_stage': chosen[0],
        'rows': rows,
    })
