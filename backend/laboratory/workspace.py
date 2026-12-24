"""Laboratory screen actions. Buttons call the same transitions the API enforces."""
from django.core.exceptions import ObjectDoesNotExist

from billing.visibility import settled
from core.models import UserCentreAccess
from core.paging import paginate
from core.staff_api import call_action, call_create, describe
from integrations.api import AnalyzerMessageViewSet
from integrations.models import AnalyzerMessage
from laboratory.api import LabOrderViewSet, LabResultViewSet, SampleBatchViewSet, SampleViewSet
from laboratory.models import LabOrder, LabResult, Sample, SampleActivity, SampleBatch


LAB_STAGES = [
    ('batch', 'Batch Generation', 'Create and dispatch sample batches'),
    (
        'receive',
        'Batch Receiving',
        'Inbound batches only — when processing centre differs from registration centre',
    ),
    (
        'process',
        'Department Receiving',
        'Same-centre batches — Accept / Missing / Reject / Hold (processing starts on Accept)',
    ),
    ('entry', 'Result Entry', 'Result entry'),
    ('review', 'First Review', 'First review / validation'),
    ('auth', 'Authenticate', 'Result authentication'),
    ('release', 'Release', 'Controlled result release'),
    ('overview', 'Overview', 'Counts, TAT, QC, analyzers'),
]


def _is_cross_centre_sample(sample):
    """True when registration centre differs from processing centre (sample.centre)."""
    visit_centre_id = getattr(getattr(getattr(sample, 'order', None), 'visit', None), 'centre_id', None)
    return bool(visit_centre_id and sample.centre_id and visit_centre_id != sample.centre_id)


def _cross_centre_sample_q():
    """Samples routed to a processing centre different from registration."""
    from django.db.models import F, Q
    return Q(order__visit__centre_id__isnull=False) & ~Q(order__visit__centre_id=F('centre_id'))


def _same_centre_sample_q():
    from django.db.models import F, Q
    return Q(order__visit__centre_id__isnull=False) & Q(order__visit__centre_id=F('centre_id'))


def _batches_with_cross_centre_samples(batches):
    from django.db.models import F, Q
    return batches.filter(
        items__sample__order__visit__centre_id__isnull=False,
    ).exclude(
        items__sample__order__visit__centre_id=F('items__sample__centre_id'),
    ).distinct()


def _batches_with_same_centre_samples(batches):
    from django.db.models import F
    return batches.filter(
        items__sample__order__visit__centre_id__isnull=False,
        items__sample__order__visit__centre_id=F('items__sample__centre_id'),
    ).distinct()


def _finish(status, body, success):
    if 200 <= status < 300:
        return True, success
    return False, describe(body)


def _receive_desk_save(request):
    """Accept / missing / reject / hold selected tubes (Batch Receiving or Department Receiving)."""
    post = request.POST
    batch_id = (post.get('batch') or '').strip()
    stage = (post.get('stage') or '').strip().lower()
    if not batch_id:
        return False, 'Open a batch before saving.'
    accept = [v for v in post.getlist('accept') if v]
    missing = [v for v in post.getlist('missing') if v]
    reject = [v for v in post.getlist('reject') if v]
    hold = [v for v in post.getlist('hold') if v]
    if not accept and not missing and not reject and not hold:
        return False, 'Select at least one sample to accept, mark missing, reject, or hold.'

    chosen_ids = set(accept) | set(missing) | set(reject) | set(hold)
    chosen_samples = {
        s.sample_id: s
        for s in Sample.objects.filter(sample_id__in=chosen_ids).select_related('order__visit')
    }
    if stage == 'receive':
        wrong = [sid for sid, sample in chosen_samples.items() if not _is_cross_centre_sample(sample)]
        if wrong:
            return (
                False,
                'Batch Receiving is only for tubes whose processing centre differs from registration. '
                'Same-centre tubes belong on Department Receiving.',
            )
    elif stage == 'process':
        wrong = [sid for sid, sample in chosen_samples.items() if _is_cross_centre_sample(sample)]
        if wrong:
            return (
                False,
                'Department Receiving is for same-centre tubes only. '
                'Cross-centre inbound batches belong on Batch Receiving.',
            )

    remarks = {}
    for key in post.keys():
        if not key.startswith('remarks-'):
            continue
        sid = key[len('remarks-'):]
        remarks[sid] = (post.get(key) or '').strip()
    reject_lines = [
        {'sample_id': sid, 'reason': remarks.get(sid) or 'Rejected at receiving'}
        for sid in reject
    ]
    payload = {
        'accept_sample_ids': accept,
        'missing_sample_ids': missing,
        'reject_lines': reject_lines,
        'hold_sample_ids': hold,
        'remarks': remarks,
        'receive_temperature': (post.get('receive_temperature') or '').strip(),
        'receive_comments': (post.get('receive_comments') or '').strip(),
    }
    status, body = call_action(SampleBatchViewSet, 'receive', request.user, batch_id, payload)
    if 200 <= status < 300:
        parts = []
        if accept:
            parts.append(f'{len(accept)} accepted')
        if missing:
            parts.append(f'{len(missing)} missing')
        if reject:
            parts.append(f'{len(reject)} rejected')
        if hold:
            parts.append(f'{len(hold)} held')
        desk = 'Batch receiving' if stage == 'receive' else 'Department receiving'
        summary = f'{desk} saved: ' + ', '.join(parts) + '.'
        if accept:
            summary += ' Accepted tubes moved to Result Entry.'
        if missing or reject:
            summary += ' Missing/rejected tubes returned for re-batching.'
        if hold and not accept and not missing and not reject:
            summary += ' Held tubes stay until cleared.'
        return True, summary
    return False, describe(body)


def _values(post, prefix, *, comment_prefix=None, flag_prefix=None, alarm_prefix=None, show_prefix=None):
    """Collect parameter values; MULTI_CHOICE may post multiple values for one key."""
    comment_prefix = comment_prefix or 'comment-'
    flag_prefix = flag_prefix or 'flag-'
    alarm_prefix = alarm_prefix or 'alarm-'
    show_prefix = show_prefix or 'show-'
    rows = []
    seen = set()
    for key in post.keys():
        if not key.startswith(prefix):
            continue
        param_id = key[len(prefix):]
        if param_id in seen:
            continue
        seen.add(param_id)
        parts = [str(v).strip() for v in post.getlist(key) if str(v).strip()]
        if not parts:
            continue
        comment = (post.get(f'{comment_prefix}{param_id}') or '').strip()
        flag = (post.get(f'{flag_prefix}{param_id}') or '').strip()
        if (post.get(f'{alarm_prefix}{param_id}') or '').strip() == 'CRITICAL' and flag in ('', 'NORMAL'):
            flag = 'CRITICAL_HIGH'
        show = post.get(f'{show_prefix}{param_id}')
        rows.append({
            'parameter': param_id,
            'value': ', '.join(parts),
            'comment': comment,
            'flag': flag,
            'show_on_report': show not in ('0', 'no', 'No', 'false'),
        })
    return rows


def _values_for_sample(post, sample_key):
    """Namespaced fields for multi-test result entry: param-<sample>-<parameter>."""
    key = str(sample_key)
    return _values(
        post,
        f'param-{key}-',
        comment_prefix=f'comment-{key}-',
        flag_prefix=f'flag-{key}-',
        alarm_prefix=f'alarm-{key}-',
        show_prefix=f'show-{key}-',
    )


def _batch_generation_save(request):
    """Create a batch and/or flag selected tubes for phlebotomy recollection.

    Recollect on the batch desk means the drawn sample is unsuitable for processing.
    The sample is marked REJECTED/UNSUITABLE so it leaves the collected queue and
    appears on Phlebotomy → Pending recollection. The new draw happens there —
    we never delete or rewrite patient order history.
    """
    post = request.POST
    user = request.user
    recollect_ids = [value for value in post.getlist('recollect_ids') if value]
    sample_ids = [value for value in post.getlist('sample_ids') if value]
    # A sample cannot be batched and sent for recollection in the same save.
    recollect_set = set(recollect_ids)
    sample_ids = [sid for sid in sample_ids if sid not in recollect_set]

    if not recollect_ids and not sample_ids:
        return False, 'Select samples to batch, or tick Recollect on tubes that need a new draw.'

    recollected = []
    errors = []
    for sid in recollect_ids:
        reason = (post.get(f'remarks-{sid}') or '').strip()
        if not reason:
            errors.append(f'Enter a Remarks reason before requesting recollection for {sid}.')
            continue
        sample = Sample.objects.filter(sample_id=sid).first()
        if sample is None:
            errors.append(f'Sample {sid} was not found.')
            continue
        status, body = call_action(SampleViewSet, 'reject', user, sample.pk, {
            'reason': reason,
            'disposition': 'UNSUITABLE',
            'corrective_action': 'Recollection requested at batch generation',
        })
        if 200 <= status < 300:
            recollected.append(sid)
        else:
            errors.append(f'{sid}: {describe(body)}')

    batch_ok = False
    batch_message = ''
    if sample_ids:
        payload = {'centre': post.get('centre'), 'sample_ids': sample_ids}
        if (post.get('department') or '').strip():
            payload['department'] = post.get('department').strip()
        status, body = call_create(SampleBatchViewSet, user, payload)
        if 200 <= status < 300:
            batch_ok = True
            code = (body or {}).get('batch_code') if isinstance(body, dict) else ''
            batch_message = f'Batch {code} created.' if code else 'Batch created.'
        else:
            errors.append(describe(body))

    if not recollected and not batch_ok:
        return False, errors[0] if errors else 'Nothing was saved.'

    parts = []
    if recollected:
        labels = ', '.join(recollected)
        parts.append(
            f'{len(recollected)} sample(s) flagged for recollection ({labels}). '
            'They now appear on Phlebotomy → Pending recollection.'
        )
    report_url = ''
    if batch_ok and isinstance(body, dict) and body.get('id'):
        from django.urls import reverse
        dispatch_status, dispatch_body = call_action(
            SampleBatchViewSet, 'dispatch_batch', user, body['id'], {},
        )
        if 200 <= dispatch_status < 300:
            report_url = reverse('batch-report', kwargs={'pk': body['id']})
            desk = _receiving_desk_name(body['id'])
            batch_message = (
                f'Batch {code} created and sent to {desk}. '
                'The batch report is opening in a new window.'
                if code else
                f'Batch created and sent to {desk}. The batch report is opening in a new window.'
            )
        else:
            batch_message = (
                f'{batch_message} It was not sent for receiving: {describe(dispatch_body)}'
            )
    if batch_ok:
        parts.append(batch_message)
    summary = ' '.join(parts)
    if errors:
        summary = f'{summary} Some rows were not saved: {errors[0]}'
    if report_url:
        return True, summary, {'popup': report_url}
    return True, summary


def _receiving_desk_name(batch_id):
    """Same-centre tubes wait at Department Receiving. Cross-centre tubes wait at Batch Receiving."""
    from laboratory.models import SampleBatch
    qs = SampleBatch.objects.filter(pk=batch_id)
    same = _batches_with_same_centre_samples(qs).exists()
    cross = _batches_with_cross_centre_samples(qs).exists()
    if same and not cross:
        return 'Department Receiving'
    if cross and not same:
        return 'Batch Receiving'
    return 'receiving'


def handle_laboratory_post(request):
    from django.core.exceptions import PermissionDenied as ScreenDenied

    from core.access import lab_stage_for_action, require_lab_stage

    action = request.POST.get('action')
    user = request.user
    post = request.POST
    stage = lab_stage_for_action(action, post.get('stage') or '')
    if stage:
        try:
            require_lab_stage(user, stage)
        except ScreenDenied as exc:
            return False, str(exc)
    if action == 'collect':
        status, body = call_action(LabOrderViewSet, 'collect', user, post.get('order'), {'note': post.get('note', '')})
        if 200 <= status < 300 and isinstance(body, dict) and body.get('id'):
            sid = body.get('sample_id') or ''
            return True, f'Sample {sid} collected. Unique barcode ready to print.', body['id']
        return _finish(status, body, 'Sample collected.')
    if action == 'recollect':
        status, body = call_action(SampleViewSet, 'recollect', user, post.get('sample'), {
            'reason': post.get('reason', ''),
            'disposition': post.get('disposition', 'SUPERSEDED'),
            'corrective_action': post.get('corrective_action', ''),
        })
        if 200 <= status < 300 and isinstance(body, dict) and body.get('id'):
            sid = body.get('sample_id') or ''
            return True, f'Recollection {sid} created. Original sample superseded. Print the new barcode.', body['id']
        return _finish(status, body, 'Recollection created.')
    if action == 'reject':
        return _finish(*call_action(SampleViewSet, 'reject', user, post.get('sample'), {
            'reason': post.get('reason', ''),
            'disposition': post.get('disposition', 'REJECTED'),
            'corrective_action': post.get('corrective_action', ''),
        }), 'Sample rejected.')
    if action == 'batch':
        return _batch_generation_save(request)
    if action == 'dispatch':
        status, body = call_action(SampleBatchViewSet, 'dispatch_batch', user, post.get('batch'), {})
        if 200 <= status < 300 and isinstance(body, dict) and body.get('id'):
            from django.urls import reverse
            report_url = reverse('batch-report', kwargs={'pk': body['id']})
            desk = _receiving_desk_name(body['id'])
            return True, f'Batch sent to {desk}. The batch report is opening in a new window.', {'popup': report_url}
        return _finish(status, body, 'Batch dispatched.')
    if action == 'receive_desk':
        return _receive_desk_save(request)
    if action == 'receive':
        return _finish(*call_action(SampleBatchViewSet, 'receive', user, post.get('batch'), {}), 'Batch received by department.')
    if action == 'start_processing':
        return _finish(*call_action(SampleViewSet, 'start_processing', user, post.get('sample'), {'notes': post.get('notes', '')}), 'Processing started.')
    if action == 'complete_processing':
        return _finish(*call_action(SampleViewSet, 'complete_processing', user, post.get('sample'), {'notes': post.get('notes', '')}), 'Processing completed.')
    if action == 'enter_result':
        sample_ids = [v for v in post.getlist('sample_ids') if v]
        if not sample_ids and post.get('sample'):
            sample_ids = [post.get('sample')]
        if len(sample_ids) > 1 or (sample_ids and any(k.startswith(f'param-{sample_ids[0]}-') for k in post.keys())):
            return _enter_results_multi(request, sample_ids)
        payload = {
            'narrative': post.get('narrative', ''),
            'remarks': post.get('remarks', ''),
            'instrument_name': post.get('instrument_name', ''),
            'values': _values(post, 'param-'),
        }
        if post.get('template'):
            payload['template'] = post.get('template')
        return _finish(*call_action(SampleViewSet, 'enter_result', user, post.get('sample'), payload), 'Draft result saved.')
    if action == 'enter_results':
        return _enter_results_multi(request, [v for v in post.getlist('sample_ids') if v])
    if action == 'reject_entry':
        return _reject_entry_results(request, [v for v in post.getlist('sample_ids') if v])
    if action == 'submit_review':
        return _finish(*call_action(LabResultViewSet, 'submit_review', user, post.get('result'), {'note': post.get('note', '')}), 'Result submitted for review.')
    if action == 'review':
        return _finish(*call_action(LabResultViewSet, 'review', user, post.get('result'), {
            'decision': post.get('decision'), 'note': post.get('note', ''),
        }), 'Review recorded.')
    if action == 'first_review':
        return _first_review_desk_action(request, decision='APPROVE')
    if action == 'reject_review':
        return _first_review_desk_action(request, decision='REJECT')
    if action == 'hold_review':
        return _first_review_desk_action(request, decision='HOLD')
    if action == 'clear_hold':
        return _first_review_desk_action(request, decision='CLEAR_HOLD')
    if action == 'skip_review':
        return _first_review_desk_action(request, decision='SKIP')
    if action == 'unskip_review':
        return _first_review_desk_action(request, decision='UNSKIP')
    if action == 'save_review_notes':
        return _save_review_notes(request)
    if action == 'authenticate':
        return _authentication_desk_action(request, decision='AUTHENTICATE')
    if action == 'hold_authentication':
        return _authentication_desk_action(request, decision='HOLD')
    if action == 'clear_authentication_hold':
        return _authentication_desk_action(request, decision='CLEAR_HOLD')
    if action == 'skip_authentication':
        return _authentication_desk_action(request, decision='SKIP')
    if action == 'unskip_authentication':
        return _authentication_desk_action(request, decision='UNSKIP')
    if action == 'save_authentication_notes':
        return _save_authentication_notes(request)
    if action == 'release':
        payload = {'note': post.get('note', '')}
        if (post.get('confirm_partial_release') or '').strip() in ('1', 'true', 'yes', 'on'):
            payload['confirm_partial_release'] = '1'
        return _finish(*call_action(LabResultViewSet, 'release', user, post.get('result'), payload), 'Result released.')
    if action == 'amend':
        return _finish(*call_action(LabResultViewSet, 'amend', user, post.get('result'), {
            'reason': post.get('reason', ''), 'narrative': post.get('narrative', ''), 'values': _values(post, 'amend-'),
        }), 'Released result amended. The previous version was kept.')
    if action == 'apply_message':
        return _finish(*call_action(AnalyzerMessageViewSet, 'apply_to_draft', user, post.get('message'), {}), 'Analyzer values saved as a draft. They are not released.')
    if action == 'tat_pause':
        return _finish(*call_action(SampleViewSet, 'tat_pause', user, post.get('sample'), {
            'reason': post.get('reason'), 'note': post.get('note', ''),
        }), 'TAT clock paused with documented reason.')
    if action == 'tat_resume':
        return _finish(*call_action(SampleViewSet, 'tat_resume', user, post.get('sample'), {
            'note': post.get('note', ''),
        }), 'TAT clock resumed.')
    if action == 'ack_escalation':
        from laboratory.api import TatEscalationViewSet
        return _finish(*call_action(TatEscalationViewSet, 'acknowledge', user, post.get('escalation'), {}), 'Escalation acknowledged.')
    return False, 'Choose a laboratory action.'


def _result_of(sample):
    try:
        return sample.result
    except ObjectDoesNotExist:
        return None


def handle_phlebotomy_post(request):
    action = request.POST.get('action')
    if action == 'collect_selected':
        return _collect_selected(request)
    if action == 'recollect_selected':
        return _recollect_selected(request)
    if action not in ('collect', 'recollect'):
        return False, 'Phlebotomy can collect a sample or record a recollection.'
    return handle_laboratory_post(request)


def _collect_selected(request):
    ids = [value for value in request.POST.getlist('order') if value]
    if not ids:
        return False, 'Select at least one test to collect.'
    note = (request.POST.get('comments') or request.POST.get('note') or '').strip()
    collector = (request.POST.get('phlebotomist') or '').strip()
    default_centre = (request.POST.get('processing_centre') or '').strip()
    collected = []
    errors = []
    last_pk = None
    for order_id in ids:
        payload = {'note': note}
        if collector:
            payload['collected_by'] = collector
        centre = (request.POST.get(f'processing_centre-{order_id}') or default_centre).strip()
        if centre:
            payload['processing_centre'] = centre
        status, body = call_action(LabOrderViewSet, 'collect', request.user, order_id, payload)
        if 200 <= status < 300:
            collected.append((body or {}).get('sample_id') or '')
            last_pk = (body or {}).get('id')
        else:
            errors.append(describe(body))
    if collected:
        _save_visit_comments(request.user, request.POST.get('visit'), note)
    if not collected:
        return False, errors[0] if errors else 'Nothing was collected.'
    labels = ', '.join(sample_id for sample_id in collected if sample_id)
    if len(collected) == 1 and not errors:
        return True, f'Sample {labels} collected. Unique barcode ready to print.', last_pk
    summary = f'Collected {len(collected)} samples ({labels}). Open each label from collection history for barcode generation.'
    if errors:
        summary = f'{summary} Some tests were not collected: {errors[0]}'
    return True, summary


def _recollect_selected(request):
    ids = [value for value in request.POST.getlist('sample') if value]
    if not ids:
        return False, 'Select at least one sample to recollect.'
    collector = (request.POST.get('phlebotomist') or '').strip()
    collected = []
    errors = []
    last_pk = None
    for sample_id in ids:
        reason = (request.POST.get(f'reason-{sample_id}') or '').strip()
        if not reason:
            errors.append('Enter a recollection reason for every selected sample.')
            continue
        payload = {
            'reason': reason,
            'disposition': (request.POST.get(f'disposition-{sample_id}') or 'SUPERSEDED').strip(),
            'corrective_action': (request.POST.get('corrective_action') or '').strip(),
        }
        if collector:
            payload['collected_by'] = collector
        centre = (
            request.POST.get(f'processing_centre-{sample_id}')
            or request.POST.get('processing_centre')
            or ''
        ).strip()
        if centre:
            payload['processing_centre'] = centre
        status, body = call_action(SampleViewSet, 'recollect', request.user, sample_id, payload)
        if 200 <= status < 300:
            collected.append((body or {}).get('sample_id') or '')
            last_pk = (body or {}).get('id')
        else:
            errors.append(describe(body))
    if collected:
        _save_visit_comments(request.user, request.POST.get('visit'), (request.POST.get('comments') or '').strip())
    if not collected:
        return False, errors[0] if errors else 'Nothing was recollected.'
    labels = ', '.join(sample_id for sample_id in collected if sample_id)
    if len(collected) == 1 and not errors:
        return True, f'Recollection {labels} is ready. The original sample was superseded and a new barcode is ready to print.', last_pk
    summary = f'Recollected {len(collected)} samples ({labels}). Print each new barcode from collection history.'
    if errors:
        summary = f'{summary} Some samples were not recollected: {errors[0]}'
    return True, summary


def _save_visit_comments(user, visit_pk, comments):
    if not visit_pk:
        return
    from patients.models import Visit
    visit = Visit.objects.filter(pk=visit_pk).first()
    if visit is None:
        return
    if not user.is_superuser and not user.centre_access.filter(centre=visit.centre, can_edit=True).exists():
        return
    text = (comments or '').strip()
    if text == (visit.comments or ''):
        return
    visit.comments = text
    visit.save(update_fields=['comments', 'updated_at'])


def build_phlebotomy_context(request):
    from urllib.parse import urlencode

    from django.db.models import Q
    from django.utils.dateparse import parse_date

    from billing.models import Invoice
    from core.models import Centre
    from referrals.services import report_referring_name

    user = request.user
    queue = (request.GET.get('queue') or 'pending').strip().lower()
    if queue not in ('pending', 'recollect'):
        queue = 'pending'
    view = (request.GET.get('view') or '').strip().lower()
    if view not in ('', 'history'):
        view = ''
    query = (request.GET.get('q') or '').strip()
    date_from = (request.GET.get('from') or '').strip()
    date_to = (request.GET.get('to') or '').strip()
    start = parse_date(date_from)
    end = parse_date(date_to)
    centre_filter = (request.GET.get('centre') or '').strip()
    browse = (request.GET.get('browse') or '').strip() == '1'
    visit_key = (request.GET.get('visit') or '').strip()

    orders = settled(
        LabOrder.objects.select_related(
            'visit__patient', 'visit__centre', 'visit__client', 'test__service_group', 'stat',
        ).filter(status__in=['ORDERED', 'COLLECTION_PENDING']),
        'lab_order_id',
    )
    samples = settled(
        Sample.objects.select_related(
            'centre', 'order__test__service_group', 'order__stat', 'order__visit__patient',
            'order__visit__centre', 'order__visit__client', 'collected_by',
        ),
        'lab_order_id', 'order_id',
        retain_started=True,
    )
    # All active business centres with a sample digit can be processing destinations.
    processing_centres = list(
        Centre.objects.filter(is_active=True, sample_code_config__is_active=True)
        .select_related('sample_code_config')
        .order_by('name')
    )
    # Collection desk is scoped by registration centre. Users only see visits/samples for
    # centres they can access; multi-centre staff see every centre they are granted.
    if user.is_superuser:
        centres = list(Centre.objects.filter(is_active=True).order_by('name'))
    else:
        centre_ids = list(user.centre_access.filter(can_view=True, centre__is_active=True).values_list('centre_id', flat=True))
        orders = orders.filter(visit__centre_id__in=centre_ids)
        samples = samples.filter(
            Q(centre_id__in=centre_ids) | Q(order__visit__centre_id__in=centre_ids)
        ).distinct()
        centres = list(Centre.objects.filter(pk__in=centre_ids, is_active=True).order_by('name'))
    if centre_filter:
        orders = orders.filter(visit__centre_id=centre_filter)
        samples = samples.filter(
            Q(centre_id=centre_filter) | Q(order__visit__centre_id=centre_filter)
        ).distinct()
    if query:
        orders = orders.filter(_visit_search(query, 'visit__') | Q(test__name__icontains=query))
        samples = samples.filter(
            _visit_search(query, 'order__visit__')
            | Q(order__test__name__icontains=query)
            | Q(sample_id__icontains=query)
        )
    if start:
        orders = orders.filter(visit__created_at__date__gte=start)
    if end:
        orders = orders.filter(visit__created_at__date__lte=end)

    pending = orders.order_by('-created_at')
    recollect_pool = samples.filter(
        Q(status='REJECTED') | Q(disposition__in=['REJECTED', 'UNSUITABLE']),
    ).exclude(status__in=['RELEASED', 'CANCELLED', 'SUPERSEDED']).filter(recollections__isnull=True)
    if start:
        recollect_pool = recollect_pool.filter(created_at__date__gte=start)
    if end:
        recollect_pool = recollect_pool.filter(created_at__date__lte=end)
    recollect_pool = recollect_pool.distinct().order_by('-created_at')

    collected = samples.filter(status='COLLECTED').order_by('-collected_at')
    collected_ever = samples.filter(collected_at__isnull=False)
    history = _collection_history(request, collected_ever)

    selected = None if browse else _selected_visit(user, visit_key, pending, recollect_pool, queue)
    desk_rows = []
    identity = None
    phlebotomists = []
    if selected is not None:
        phlebotomists = _phlebotomists(selected.centre, user)
        if queue == 'recollect':
            for sample in recollect_pool.filter(order__visit=selected):
                _decorate_order(sample.order)
                desk_rows.append({'kind': 'sample', 'order': sample.order, 'sample': sample, 'reason': sample.rejection_reason})
        else:
            for order in pending.filter(visit=selected):
                _decorate_order(order)
                desk_rows.append({'kind': 'order', 'order': order, 'sample': None, 'reason': ''})
        identity = _identity(selected, report_referring_name, Invoice)

    filters = {}
    if query:
        filters['q'] = query
    if date_from:
        filters['from'] = date_from
    if date_to:
        filters['to'] = date_to
    if centre_filter:
        filters['centre'] = centre_filter
    filter_qs = urlencode(filters)
    desk_centre = identity['centre'] if identity else None
    if desk_centre is None and centre_filter:
        desk_centre = next((centre for centre in centres if str(centre.pk) == centre_filter), None)
    if desk_centre is None and len(centres) == 1:
        desk_centre = centres[0]

    pending_page = paginate(request, pending, 'opage')
    for order in pending_page:
        _decorate_order(order)
    recollect_page = paginate(request, recollect_pool, 'rpage')
    for sample in recollect_page:
        _decorate_order(sample.order)

    return {
        'queue': queue,
        'desk_view': view,
        'browse': browse,
        'search_query': query,
        'date_from': date_from,
        'date_to': date_to,
        'centre_filter': centre_filter,
        'centres': centres,
        'processing_centres': processing_centres,
        'desk_centre': desk_centre,
        'filter_qs': filter_qs,
        'pending_href': '?' + urlencode({**filters, 'queue': 'pending'}),
        'recollect_href': '?' + urlencode({**filters, 'queue': 'recollect'}),
        'history_href': '?' + urlencode({**filters, 'queue': queue, 'view': 'history', **({'visit': str(selected.pk)} if selected else {})}),
        'clear_href': '?' + urlencode({**filters, 'queue': queue, 'browse': '1'}),
        'pending_orders': pending_page,
        'recollect_samples': recollect_page,
        'collected_samples': paginate(request, collected, 'cpage'),
        'collection_history': paginate(request, history, 'hpage'),
        'pending_count': pending.count(),
        'recollect_count': recollect_pool.count(),
        'collected_count': collected.count(),
        'history_count': collected_ever.count(),
        'history_query': (request.GET.get('hq') or '').strip(),
        'history_from': (request.GET.get('hfrom') or '').strip(),
        'history_to': (request.GET.get('hto') or '').strip(),
        'selected_visit': selected,
        'identity': identity,
        'desk_rows': desk_rows,
        'phlebotomists': phlebotomists,
    }


def _visit_search(text, prefix):
    from django.db.models import Q
    return (
        Q(**{f'{prefix}visit_id__icontains': text})
        | Q(**{f'{prefix}patient__uhid__icontains': text})
        | Q(**{f'{prefix}patient__first_name__icontains': text})
        | Q(**{f'{prefix}patient__last_name__icontains': text})
        | Q(**{f'{prefix}patient__other_names__icontains': text})
        | Q(**{f'{prefix}patient__phone_number__icontains': text})
    )


def _selected_visit(user, visit_key, pending, recollect_pool, queue):
    from patients.models import Visit

    visit = None
    if visit_key:
        visit = Visit.objects.select_related('patient', 'centre', 'client').filter(pk=visit_key).first()
        if visit is None:
            visit = Visit.objects.select_related('patient', 'centre', 'client').filter(visit_id=visit_key).first()
    elif queue == 'recollect':
        sample = recollect_pool.select_related('order__visit__patient', 'order__visit__centre', 'order__visit__client').first()
        visit = sample.order.visit if sample else None
    else:
        order = pending.select_related('visit__patient', 'visit__centre', 'visit__client').first()
        visit = order.visit if order else None
    if visit is None:
        return None
    if user.is_superuser or user.centre_access.filter(centre=visit.centre, can_view=True, centre__is_active=True).exists():
        return visit
    return None


def _phlebotomists(centre, user):
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    rows = list(
        get_user_model().objects.filter(is_active=True).filter(
            Q(groups__name='Phlebotomist') | Q(pk=user.pk),
        ).filter(
            Q(is_superuser=True) | Q(centre_access__centre=centre, centre_access__can_view=True) | Q(pk=user.pk),
        ).distinct().order_by('first_name', 'last_name', 'username')
    )
    if user.is_authenticated and user not in rows:
        rows.insert(0, user)
    return rows


def _identity(visit, referring_name, invoice_model):
    from django.urls import reverse

    patient = visit.patient
    invoice = invoice_model.objects.filter(visit=visit).exclude(status='CANCELLED').order_by('created_at').first()
    referring = referring_name(visit) or (visit.client_name or '').strip()
    sex = patient.get_sex_display() if patient.sex else ''
    age = _age_text(patient)
    request_form = (
        visit.documents.filter(document_type__in=('REGISTRATION', 'REFERRAL'))
        .order_by('-created_at')
        .first()
    )
    return {
        'visit': visit,
        'patient': patient,
        'name': _patient_name(patient),
        'gender_age': ' / '.join(part for part in (sex, age) if part),
        'mobile': _mobile(patient),
        'referring': referring,
        'channel': visit.get_referral_source_display(),
        'bill_date': invoice.created_at if invoice else visit.created_at,
        'centre': visit.centre,
        'request_form': request_form,
        'request_form_url': (
            f"{reverse('patient-document-download', args=[request_form.pk])}?inline=1"
            if request_form else ''
        ),
        'request_form_label': (
            request_form.get_document_type_display() if request_form else ''
        ),
    }


def _patient_name(patient):
    return ' '.join(part for part in (patient.title, patient.first_name, patient.other_names, patient.last_name) if (part or '').strip())


def _mobile(patient):
    code = (patient.phone_country_code or '').strip()
    number = (patient.phone_number or '').strip()
    if code and number:
        return f'{code}{number}' if code.startswith('+') else f'+{code}{number}'
    return number or code


def _age_text(patient):
    from decimal import Decimal

    from django.utils import timezone

    from laboratory.services import age_years

    years = age_years(patient)
    if years is None:
        return ''
    whole = int(years)
    if whole >= 1:
        unit = 'Year' if whole == 1 else 'Years'
        return f'{whole} {unit}'
    months = int((years * Decimal('12')).to_integral_value())
    if months >= 1:
        unit = 'Month' if months == 1 else 'Months'
        return f'{months} {unit}'
    days = max((timezone.localdate() - patient.date_of_birth).days, 0)
    unit = 'Day' if days == 1 else 'Days'
    return f'{days} {unit}'


def _decorate_order(order):
    test = order.test
    name = (test.name or '').lower()
    order.desk_group = test.service_group.name if getattr(test, 'service_group_id', None) else ''
    order.desk_specimen = (test.specimen or '').strip()
    order.desk_vacutainer = (test.container or '').strip()
    order.desk_prereq = (test.collection_requirements or '').strip()
    stat = order.stat
    if not stat or stat.is_default or (stat.name or '').strip().lower() in {'normal', 'routine', 'regular'}:
        order.desk_routine = 'Routine'
    else:
        order.desk_routine = stat.name
    order.desk_history = (order.visit.clinical_history or '').strip()
    order.desk_bt = 'Yes' if any(token in name for token in ('bleeding time', 'clotting time', 'bt/ct', 'prothrombin', 'aptt')) else ''
    order.desk_mantoux = 'Yes' if 'mantoux' in name or 'tuberculin' in name else ''
    if any(token in name for token in ('histo', 'biopsy', 'gross', 'cytolog')):
        order.desk_gross = (test.handling_instructions or '').strip()
    else:
        order.desk_gross = ''


def _collection_history(request, samples):
    """Every sample that was collected, including those that later left phlebotomy."""
    from django.db.models import Q
    from django.utils.dateparse import parse_date

    history = samples
    text = (request.GET.get('hq') or '').strip()
    if text:
        history = history.filter(
            Q(sample_id__icontains=text)
            | Q(order__visit__visit_id__icontains=text)
            | Q(order__visit__patient__uhid__icontains=text)
            | Q(order__visit__patient__first_name__icontains=text)
            | Q(order__visit__patient__last_name__icontains=text)
            | Q(order__test__name__icontains=text)
        )
    start = parse_date(request.GET.get('hfrom') or '')
    end = parse_date(request.GET.get('hto') or '')
    if start:
        history = history.filter(collected_at__date__gte=start)
    if end:
        history = history.filter(collected_at__date__lte=end)
    return history.order_by('-collected_at', '-created_at')


def _annotate_samples(queryset, *, with_entry_fields=False):
    from laboratory.templates_svc import entry_fields_for_sample

    rows = list(queryset)
    for sample in rows:
        sample.result_row = _result_of(sample)
        sample.open_processing = any(row.completed_at is None for row in sample.processing_records.all())
        sample.recent_activities = list(sample.activities.select_related('performed_by').order_by('-created_at')[:8])
        if with_entry_fields:
            template, fields = entry_fields_for_sample(sample)
            sample.entry_template = template
            sample.entry_fields = fields
    return rows


def _age_label(patient):
    dob = getattr(patient, 'date_of_birth', None)
    if not dob:
        return ''
    from django.utils import timezone
    today = timezone.localdate()
    years = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    return f'{years} Yrs'


def _tat_label(sample):
    minutes = getattr(sample.order.test, 'tat_target_minutes', None)
    if not minutes:
        return '—'
    return f'{minutes // 60}:{minutes % 60:02d}'


def _entry_filters(request):
    selected = []
    for raw in request.GET.getlist('emulti'):
        for part in str(raw).split(','):
            part = part.strip()
            if part and part not in selected:
                selected.append(part)
    esel = (request.GET.get('esel') or '').strip()
    if esel and esel not in selected:
        selected.insert(0, esel)
    return {
        'evid': (request.GET.get('evid') or '').strip(),
        'esid': (request.GET.get('esid') or '').strip(),
        'egroup': (request.GET.get('egroup') or '').strip(),
        'etest': (request.GET.get('etest') or '').strip(),
        'efrom': (request.GET.get('efrom') or '').strip(),
        'eto': (request.GET.get('eto') or '').strip(),
        'eloc': (request.GET.get('eloc') or '').strip(),
        'echannel': (request.GET.get('echannel') or '').strip(),
        'elist': (request.GET.get('elist') or 'completed').strip().lower(),
        'esel': esel,
        'etemplate': (request.GET.get('etemplate') or '').strip(),
        'emulti': selected,
    }


def _enter_results_multi(request, sample_ids):
    """Save draft results for one or many selected samples on the entry desk."""
    ids = []
    seen = set()
    for value in sample_ids or []:
        value = str(value).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        ids.append(value)
    if not ids:
        return False, 'Select at least one test to save.'
    shared_narrative = (request.POST.get('narrative') or '').strip()
    shared_remarks = (request.POST.get('remarks') or '').strip()
    shared_instrument = (request.POST.get('instrument_name') or '').strip()
    ok = 0
    errors = []
    attempted = 0
    for sample_id in ids:
        values = _values_for_sample(request.POST, sample_id)
        narrative = (request.POST.get(f'narrative-{sample_id}') or shared_narrative or '').strip()
        remarks = (request.POST.get(f'remarks-{sample_id}') or shared_remarks or '').strip()
        instrument = (request.POST.get(f'instrument-{sample_id}') or shared_instrument or '').strip()
        from laboratory.profile_entry import extras_from_post
        extras = extras_from_post(request.POST, sample_id)
        if not values and not narrative and not any(extras.values()):
            continue
        attempted += 1
        payload = {
            'narrative': narrative,
            'remarks': remarks,
            'instrument_name': instrument,
            'values': values,
            'kit_rows': extras['kit_rows'],
            'sections': extras['sections'],
            'susceptibility': extras['susceptibility'],
        }
        template = (request.POST.get(f'template-{sample_id}') or request.POST.get('template') or '').strip()
        if template:
            payload['template'] = template
        status, body = call_action(SampleViewSet, 'enter_result', request.user, sample_id, payload)
        if 200 <= status < 300:
            ok += 1
        else:
            errors.append(describe(body))
    if not attempted:
        return False, 'Enter at least one parameter value or a comment before saving.'
    if ok and not errors:
        return True, f'Draft result saved for {ok} test(s).'
    if ok and errors:
        return False, f'Saved {ok} test(s); others failed: {errors[0]}'
    return False, errors[0] if errors else 'Could not save draft results.'


def _review_filters(request):
    return {
        'rvid': (request.GET.get('rvid') or '').strip(),
        'rsid': (request.GET.get('rsid') or '').strip(),
        'rgroup': (request.GET.get('rgroup') or '').strip(),
        'rtest': (request.GET.get('rtest') or '').strip(),
        'rfrom': (request.GET.get('rfrom') or '').strip(),
        'rto': (request.GET.get('rto') or '').strip(),
        'rloc': (request.GET.get('rloc') or '').strip(),
        'rchannel': (request.GET.get('rchannel') or '').strip(),
        'rcollector': (request.GET.get('rcollector') or '').strip(),
        'rlist': (request.GET.get('rlist') or 'queue').strip().lower(),
        'rsel': (request.GET.get('rsel') or '').strip(),
        'rstat': (request.GET.get('rstat') or '').strip() in ('1', 'on', 'true'),
    }


def _review_filter_qs(filters, *, extra=None):
    from urllib.parse import urlencode
    data = {k: v for k, v in filters.items() if v not in ('', False, None)}
    if filters.get('rstat'):
        data['rstat'] = '1'
    if extra:
        data.update(extra)
    return urlencode(data)


def _first_review_result_ids(post):
    ids = [value for value in post.getlist('result_ids') if value]
    if post.get('result'):
        ids.append(post.get('result'))
    # Preserve order, drop blanks/duplicates.
    seen = set()
    ordered = []
    for value in ids:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return ordered


def _first_review_desk_action(request, *, decision):
    """Apply First Review / hold / skip to one or many selected results."""
    ids = _first_review_result_ids(request.POST)
    if not ids:
        return False, 'Select at least one result in the worklist.'
    note = (request.POST.get('note') or '').strip()
    ok = 0
    errors = []
    for result_id in ids:
        if decision == 'APPROVE':
            status, body = call_action(LabResultViewSet, 'review', request.user, result_id, {
                'decision': 'APPROVE', 'note': note,
            })
        elif decision == 'REJECT':
            status, body = call_action(LabResultViewSet, 'review', request.user, result_id, {
                'decision': 'REJECT', 'note': note,
            })
        elif decision == 'HOLD':
            status, body = call_action(LabResultViewSet, 'hold_review', request.user, result_id, {'note': note})
        elif decision == 'CLEAR_HOLD':
            status, body = call_action(LabResultViewSet, 'clear_hold', request.user, result_id, {'note': note})
        elif decision == 'SKIP':
            status, body = call_action(LabResultViewSet, 'skip_review', request.user, result_id, {'note': note})
        elif decision == 'UNSKIP':
            status, body = call_action(LabResultViewSet, 'unskip_review', request.user, result_id, {'note': note})
        else:
            return False, 'Unknown first-review action.'
        if 200 <= status < 300:
            ok += 1
        else:
            errors.append(describe(body))
    labels = {
        'APPROVE': 'First review approved',
        'REJECT': 'Result rejected for correction',
        'HOLD': 'Placed on hold',
        'CLEAR_HOLD': 'Hold cleared',
        'SKIP': 'Skipped in worklist',
        'UNSKIP': 'Returned to worklist',
    }
    if ok and not errors:
        return True, f'{labels[decision]} for {ok} result(s).'
    if ok and errors:
        return False, f'{labels[decision]} for {ok}; others failed: {errors[0]}'
    return False, errors[0] if errors else 'First review action failed.'


def _save_review_notes(request):
    from django.core.exceptions import PermissionDenied, ValidationError

    from laboratory.api import require
    from laboratory.models import LabResult

    result_id = (request.POST.get('result') or '').strip()
    if not result_id:
        return False, 'Open a result before saving review notes.'
    result = LabResult.objects.select_related('sample__centre').filter(pk=result_id).first()
    if result is None:
        return False, 'Result not found.'
    try:
        require(request.user, result.sample.centre, 'can_edit')
    except (PermissionDenied, ValidationError) as exc:
        return False, str(exc)
    if result.status not in ('DRAFT', 'SUBMITTED'):
        return False, 'Notes can only be updated on draft or submitted results.'
    result.narrative = (request.POST.get('narrative') or '').strip()
    result.remarks = (request.POST.get('remarks') or '').strip()
    result.save(update_fields=['narrative', 'remarks', 'updated_at'])
    return True, 'Review comments and remarks saved.'


def _authentication_desk_action(request, *, decision):
    """Apply Authenticate / hold / skip to one or many selected reviewed results."""
    ids = _first_review_result_ids(request.POST)
    if not ids:
        return False, 'Select at least one result in the Authentication worklist.'
    note = (request.POST.get('note') or '').strip()
    shared = (request.POST.get('shared_report') or '').strip().lower() in ('1', 'true', 'yes', 'on')
    ok = 0
    errors = []
    for result_id in ids:
        if decision == 'AUTHENTICATE':
            payload = {'note': note, 'shared_report': '1' if shared else '0'}
            status, body = call_action(LabResultViewSet, 'authenticate', request.user, result_id, payload)
        elif decision == 'HOLD':
            status, body = call_action(LabResultViewSet, 'hold_authentication', request.user, result_id, {'note': note})
        elif decision == 'CLEAR_HOLD':
            status, body = call_action(LabResultViewSet, 'clear_authentication_hold', request.user, result_id, {'note': note})
        elif decision == 'SKIP':
            status, body = call_action(LabResultViewSet, 'skip_authentication', request.user, result_id, {'note': note})
        elif decision == 'UNSKIP':
            status, body = call_action(LabResultViewSet, 'unskip_authentication', request.user, result_id, {'note': note})
        else:
            return False, 'Unknown authentication action.'
        if 200 <= status < 300:
            ok += 1
        else:
            errors.append(describe(body))
    labels = {
        'AUTHENTICATE': 'Authenticated',
        'HOLD': 'Placed on authentication hold',
        'CLEAR_HOLD': 'Authentication hold cleared',
        'SKIP': 'Skipped in authentication worklist',
        'UNSKIP': 'Returned to authentication worklist',
    }
    if ok and not errors:
        return True, f'{labels[decision]} for {ok} result(s).'
    if ok and errors:
        return False, f'{labels[decision]} for {ok}; others failed: {errors[0]}'
    return False, errors[0] if errors else 'Authentication action failed.'


def _save_authentication_notes(request):
    from django.core.exceptions import PermissionDenied, ValidationError

    from laboratory.api import require
    from laboratory.models import LabResult

    result_id = (request.POST.get('result') or '').strip()
    if not result_id:
        return False, 'Open a result before saving authentication notes.'
    result = LabResult.objects.select_related('sample__centre').filter(pk=result_id).first()
    if result is None:
        return False, 'Result not found.'
    try:
        require(request.user, result.sample.centre, 'can_approve')
    except (PermissionDenied, ValidationError) as exc:
        return False, str(exc)
    if result.status != 'REVIEWED':
        return False, 'Notes can only be updated on reviewed results awaiting authentication.'
    result.narrative = (request.POST.get('narrative') or '').strip()
    result.remarks = (request.POST.get('remarks') or '').strip()
    result.shared_report = (request.POST.get('shared_report') or '').strip().lower() in ('1', 'true', 'yes', 'on')
    result.save(update_fields=['narrative', 'remarks', 'shared_report', 'updated_at'])
    return True, 'Authentication comments, remarks, and shared-report flag saved.'


def _auth_filters(request):
    return {
        'auhid': (request.GET.get('auhid') or '').strip(),
        'avid': (request.GET.get('avid') or '').strip(),
        'asid': (request.GET.get('asid') or '').strip(),
        'agroup': (request.GET.get('agroup') or '').strip(),
        'atest': (request.GET.get('atest') or '').strip(),
        'afrom': (request.GET.get('afrom') or '').strip(),
        'ato': (request.GET.get('ato') or '').strip(),
        'aloc': (request.GET.get('aloc') or '').strip(),
        'achannel': (request.GET.get('achannel') or '').strip(),
        'actype': (request.GET.get('actype') or '').strip(),
        'award': (request.GET.get('award') or '').strip(),
        'adoctor': (request.GET.get('adoctor') or '').strip(),
        'acare': (request.GET.get('acare') or '').strip(),
        'alist': (request.GET.get('alist') or 'queue').strip().lower(),
        'asel': (request.GET.get('asel') or '').strip(),
        'astat': (request.GET.get('astat') or '').strip() in ('1', 'on', 'true'),
        'aview': (request.GET.get('aview') or 'grid').strip().lower(),
    }


def _auth_filter_qs(filters, *, extra=None):
    from urllib.parse import urlencode
    data = {k: v for k, v in filters.items() if v not in ('', False, None)}
    if filters.get('astat'):
        data['astat'] = '1'
    if extra:
        data.update(extra)
    return urlencode(data)


def _build_auth_context(request, results, centre_rows):
    """Authentication desk: filters, services list, pending holds, patient banner, result grid."""
    from django.db.models import Q
    from django.utils.dateparse import parse_date

    from laboratory.models import ServiceGroup
    from laboratory.templates_svc import entry_fields_for_sample
    from patients.models import CHANNEL_CHOICES, ClientType, Visit
    from referrals.models import ReferralAttribution, ReferralDoctor

    filters = _auth_filters(request)
    base = results.filter(status='REVIEWED').select_related(
        'sample__centre', 'sample__order__test__service_group', 'sample__order__stat',
        'sample__order__visit__patient', 'sample__order__visit__centre', 'sample__order__visit__client',
        'sample__order__visit__client__client_type', 'entered_by', 'reviewed_by', 'auth_held_by',
    ).prefetch_related('values__parameter', 'sample__order__visit__documents', 'reviews')

    queue = base
    if filters['auhid']:
        queue = queue.filter(sample__order__visit__patient__uhid__icontains=filters['auhid'])
    if filters['avid']:
        queue = queue.filter(sample__order__visit__visit_id__icontains=filters['avid'])
    if filters['asid']:
        queue = queue.filter(sample__sample_id__icontains=filters['asid'])
    if filters['agroup'].isdigit():
        queue = queue.filter(sample__order__test__service_group_id=int(filters['agroup']))
    if filters['atest']:
        queue = queue.filter(sample__order__test__name__icontains=filters['atest'])
    start = parse_date(filters['afrom'])
    end = parse_date(filters['ato'])
    if start:
        queue = queue.filter(Q(reviewed_at__date__gte=start) | Q(sample__collected_at__date__gte=start))
    if end:
        queue = queue.filter(Q(reviewed_at__date__lte=end) | Q(sample__collected_at__date__lte=end))
    if filters['aloc']:
        queue = queue.filter(sample__centre_id=filters['aloc'])
    if filters['achannel']:
        queue = queue.filter(sample__order__visit__referral_source=filters['achannel'])
    if filters['actype']:
        queue = queue.filter(
            Q(sample__order__visit__client__client_type_code=filters['actype'])
            | Q(sample__order__visit__client__client_type_id=filters['actype'])
        )
    if filters['award']:
        queue = queue.filter(sample__order__visit__ward_name__icontains=filters['award'])
    if filters['acare']:
        queue = queue.filter(sample__order__visit__care_setting=filters['acare'])
    if filters['adoctor']:
        queue = queue.filter(
            Q(sample__order__visit__referral_attribution__doctor__first_name__icontains=filters['adoctor'])
            | Q(sample__order__visit__referral_attribution__doctor__last_name__icontains=filters['adoctor'])
            | Q(sample__order__visit__referral_attribution__doctor__doctor_code__icontains=filters['adoctor'])
        )
    if filters['astat']:
        queue = queue.filter(sample__order__stat__name__icontains='stat')

    chip = filters['alist']
    if chip == 'holds':
        queue = queue.filter(auth_on_hold=True)
    elif chip == 'skipped':
        queue = queue.filter(auth_skipped=True)
    else:
        queue = queue.filter(auth_on_hold=False, auth_skipped=False)

    queue = queue.distinct().order_by('-reviewed_at', '-updated_at')
    page = paginate(request, queue, 'apage')
    for row in page.object_list:
        row.tat_label = _tat_label(row.sample)
        row.has_critical = any((v.flag or '').startswith('CRITICAL') for v in row.values.all())
        row.has_abnormal = any(
            (v.flag or '') in ('LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH') for v in row.values.all()
        )

    selected = None
    if filters['asel']:
        from django.core.exceptions import ValidationError
        try:
            selected = base.filter(pk=filters['asel']).first()
        except (ValidationError, ValueError):
            selected = None
    if selected is None and page.object_list:
        selected = page.object_list[0]

    work = None
    if selected is not None:
        visit = selected.sample.order.visit
        patient = visit.patient
        doctor = ''
        doctor_mobile = ''
        attribution = ReferralAttribution.objects.select_related('doctor').filter(visit=visit).first()
        if attribution and attribution.doctor_id:
            doctor = str(attribution.doctor)
            doctor_mobile = attribution.doctor.phone or ''
        client = visit.client
        client_mobile = ''
        if client is not None:
            client_mobile = (
                getattr(client, 'contact_mobile_1', '')
                or getattr(client, 'phone', '')
                or ''
            )
        siblings = list(
            base.filter(sample__order__visit=visit)
            .filter(Q(pk=selected.pk) | Q(auth_on_hold=False, auth_skipped=False) | Q(auth_on_hold=True))
            .order_by('sample__order__test__name', 'sample__sample_id')
        )
        if selected.auth_on_hold or selected.auth_skipped:
            if selected not in siblings:
                siblings.insert(0, selected)
        panels = []
        critical_at = None
        history = []
        for result in siblings:
            template, fields = entry_fields_for_sample(result.sample, result.template)
            saved = {row.parameter_id: row for row in result.values.all()}
            for field in fields:
                row = saved.get(field['parameter'].pk)
                flag = row.flag if row else ''
                field['saved_value'] = row.value if row else ''
                field['value_html'] = _rich_result_html(field['saved_value'])
                field['saved_flag'] = flag
                field['saved_comment'] = row.comment if row else ''
                field['saved_show'] = row.show_on_report if row else field['include_in_report']
                field['reference_text'] = (
                    row.reference_display if row and row.reference_display else field.get('reference_display') or ''
                )
                field['alarm'] = 'CRITICAL' if (flag or '').startswith('CRITICAL') else ''
                field['is_abnormal'] = flag in ('LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH')
                if field['alarm'] and (critical_at is None or result.updated_at > critical_at):
                    critical_at = result.updated_at
            panels.append({
                'result': result,
                'sample': result.sample,
                'template': template,
                'fields': fields,
            })
            for review in result.reviews.all()[:8]:
                history.append({
                    'when': review.created_at,
                    'action': review.get_action_display(),
                    'by': review.reviewer.get_username() if review.reviewer_id else '—',
                    'note': review.note or '',
                    'sample_id': result.sample.sample_id,
                })
        history.sort(key=lambda item: item['when'] or 0, reverse=True)
        weight_height = ''
        if visit.weight_kg is not None or visit.height_cm is not None:
            weight_height = (
                f'{visit.weight_kg if visit.weight_kg is not None else "—"} / '
                f'{visit.height_cm if visit.height_cm is not None else "—"}'
            )
        documents = list(visit.documents.all()[:12])
        work = {
            'focus': selected,
            'panels': panels,
            'patient': {
                'uhid': patient.uhid,
                'name': f'{patient.first_name} {patient.last_name}'.strip().upper(),
                'title': getattr(patient, 'title', '') or '',
                'sex': patient.get_sex_display() if patient.sex else '',
                'age': _age_label(patient),
                'mobile': f'{patient.phone_country_code} {patient.phone_number}'.strip(),
                'alt_mobile': getattr(patient, 'alt_phone', '') or '',
                'visit_id': visit.visit_id,
                'visit_date': visit.created_at,
                'client': (client.name if client else visit.client_name) or '',
                'client_mobile': client_mobile,
                'channel': visit.get_referral_source_display(),
                'centre': visit.centre.name,
                'doctor': doctor,
                'doctor_mobile': doctor_mobile,
                'ward': visit.ward_name or '',
                'bed': visit.bed_number or '',
                'room': visit.room_number or '',
                'care_setting': visit.get_care_setting_display() if visit.care_setting else '',
                'weight_height': weight_height,
                'clinical_history': visit.clinical_history or '',
                'visit_comments': visit.comments or '',
            },
            'narrative': selected.narrative or '',
            'remarks': selected.remarks or '',
            'shared_report': selected.shared_report,
            'critical_at': critical_at,
            'documents': documents,
            'history': history[:20],
            'filter_qs': _auth_filter_qs(filters),
            'preview_url': f'/api/lab-results/{selected.pk}/pdf/?preview=1',
        }

    holds = base.filter(auth_on_hold=True).order_by('-auth_hold_at', '-updated_at')[:20]
    wards = (
        Visit.objects.exclude(ward_name='')
        .order_by('ward_name')
        .values_list('ward_name', flat=True)
        .distinct()[:40]
    )
    user = request.user
    has_signature = bool(getattr(getattr(user, 'signature', None), 'name', ''))
    return {
        'auth_results': page,
        'auth_filters': filters,
        'auth_work': work,
        'auth_holds': holds,
        'auth_hold_count': base.filter(auth_on_hold=True).count(),
        'auth_groups': ServiceGroup.objects.order_by('name'),
        'auth_centres': centre_rows,
        'auth_channels': CHANNEL_CHOICES,
        'auth_client_types': ClientType.objects.filter(is_active=True).order_by('sort_order', 'name'),
        'auth_wards': list(wards),
        'auth_care_settings': Visit.CARE_SETTINGS,
        'auth_doctors': ReferralDoctor.objects.filter(is_active=True).order_by('last_name', 'first_name')[:80],
        'auth_clear_href': '?stage=auth',
        'auth_filter_qs': _auth_filter_qs(filters),
        'auth_user_has_signature': has_signature,
        'auth_same_user_lifecycle_centres': {
            str(row.centre_id)
            for row in user.centre_access.filter(can_view=True, centre__allow_same_user_result_lifecycle=True)
        } if hasattr(user, 'centre_access') else set(),
        'auth_flags': [
            ('', '—'),
            ('NORMAL', 'N'),
            ('LOW', 'L'),
            ('HIGH', 'H'),
            ('CRITICAL_LOW', 'CL'),
            ('CRITICAL_HIGH', 'CH'),
        ],
    }


def _rich_result_html(value):
    """Safe HTML for a text or comment result, including older plain wording."""
    from laboratory.interpretation import sanitize_interpretation
    try:
        return sanitize_interpretation(value or '')
    except Exception:
        return ''


def _entry_panel_for_sample(sample, *, preferred_template=None):
    """Build one test panel (fields + saved values) for the result-entry grid."""
    from laboratory.templates_svc import entry_fields_for_sample
    from laboratory.models import ResultTemplate

    sample.result_row = _result_of(sample)
    sample.tat_label = _tat_label(sample)
    template, fields = entry_fields_for_sample(sample, preferred_template)
    saved = {}
    if sample.result_row:
        for row in sample.result_row.values.select_related('parameter'):
            saved[row.parameter_id] = row
    for field in fields:
        row = saved.get(field['parameter'].pk)
        field['saved_value'] = row.value if row else ''
        field['value_html'] = _rich_result_html(field['saved_value'])
        field['saved_choices'] = [part.strip() for part in (row.value or '').split(',') if part.strip()] if row else []
        field['saved_flag'] = row.flag if row else ''
        field['saved_comment'] = row.comment if row else ''
        field['saved_show'] = row.show_on_report if row else field['include_in_report']
        field['alarm'] = 'CRITICAL' if (field['saved_flag'] or '').startswith('CRITICAL') else ''
        # Plain preview for the param-note cell (HTML comments from the word editor).
        comment = field['saved_comment'] or ''
        field['comment_preview'] = (
            comment.replace('<br>', ' ').replace('<br/>', ' ').replace('<br />', ' ')
        )
        for tag in ('</p>', '</div>', '</li>'):
            field['comment_preview'] = field['comment_preview'].replace(tag, ' ')
        while '<' in field['comment_preview'] and '>' in field['comment_preview']:
            start = field['comment_preview'].find('<')
            end = field['comment_preview'].find('>', start)
            if end < 0:
                break
            field['comment_preview'] = field['comment_preview'][:start] + field['comment_preview'][end + 1:]
        field['comment_preview'] = ' '.join(field['comment_preview'].split())
    templates = list(
        ResultTemplate.objects.filter(test=sample.order.test, is_active=True)
        .exclude(status='RETIRED')
        .order_by('-version', 'name')
    )
    from laboratory.profiles import profile_of
    profile = profile_of(template)
    groups = []
    sections = []
    if profile != 'LEGACY' and template is not None:
        saved_sections = {}
        if sample.result_row:
            saved_sections = {row.key: row.body for row in sample.result_row.section_texts.all()}
        for section in template.sections.order_by('display_order', 'id'):
            sections.append({
                'key': section.key,
                'title': section.title,
                'body': saved_sections.get(section.key, section.body),
            })
        for group in sample.order.test.parameter_groups.prefetch_related('fields').order_by('display_order', 'name'):
            groups.append(group)
    return {
        'sample': sample,
        'template': template,
        'fields': fields,
        'templates': templates,
        'profile': profile,
        'groups': groups,
        'sections': sections,
        'narrative': sample.result_row.narrative if sample.result_row else '',
        'remarks': sample.result_row.remarks if sample.result_row else '',
        'instrument_name': sample.result_row.instrument_name if sample.result_row else '',
    }


def _entry_chip(queryset, chip):
    from django.db.models import Q

    if chip == 'stat':
        return queryset.filter(order__stat__name__icontains='stat')
    if chip == 'retest':
        return queryset.filter(recollection_of__isnull=False)
    if chip == 'outsourced':
        return queryset.filter(Q(order__test__default_outsource=True) | Q(order__test__is_outsourceable=True))
    return queryset


def _entry_pending_patients(queryset):
    """One row per visit, latest activity first."""
    rows = []
    seen = {}
    for sample in queryset:
        visit = sample.order.visit
        patient = visit.patient
        row = seen.get(visit.pk)
        if row is None:
            name = ' '.join(
                part for part in (patient.title, patient.first_name, patient.last_name) if part
            ).strip()
            row = {
                'visit_pk': str(visit.pk),
                'visit_id': visit.visit_id,
                'visit_date': visit.created_at,
                'uhid': patient.uhid or '',
                'name': name,
                'mobile': f'{patient.phone_country_code} {patient.phone_number}'.strip(),
                'sample_ids': [],
            }
            seen[visit.pk] = row
            rows.append(row)
        if sample.sample_id not in row['sample_ids']:
            row['sample_ids'].append(sample.sample_id)
    for row in rows:
        ids = row['sample_ids']
        row['sample_label'] = ids[0] if len(ids) == 1 else f'{ids[0]} +{len(ids) - 1}'
    return rows


def _return_order_to_department_receive(order, user, note):
    """Move the order workflow back to the step that Department Receiving accepts from."""
    from workflows.models import OrderWorkflowEvent, OrderWorkflowInstance, WorkflowTransition

    instance = OrderWorkflowInstance.objects.filter(lab_order=order).select_related(
        'current_step', 'workflow',
    ).first()
    if instance is None:
        return
    transition = (
        WorkflowTransition.objects.filter(workflow=instance.workflow, action='receive')
        .select_related('from_step')
        .order_by('from_step__sort_order')
        .first()
    )
    if transition is None:
        return
    target = transition.from_step
    if instance.current_step_id != target.pk or instance.completed:
        OrderWorkflowEvent.objects.create(
            instance=instance,
            from_step=instance.current_step,
            to_step=target,
            action='return_department',
            actor=user if getattr(user, 'is_authenticated', False) else None,
            note=(note or '')[:500],
        )
        instance.current_step = target
    instance.completed = False
    instance.completed_at = None
    instance.save(update_fields=['current_step', 'completed', 'completed_at', 'updated_at'])


def _reject_entry_results(request, sample_ids):
    """Send selected result-entry tests back to Department Receiving."""
    from django.core.exceptions import ObjectDoesNotExist, PermissionDenied, ValidationError
    from django.db import transaction
    from django.utils import timezone

    from laboratory.api import require, set_status
    from laboratory.models import Sample

    ids = []
    seen = set()
    for value in sample_ids or []:
        value = str(value).strip()
        if not value or value in seen:
            continue
        seen.add(value)
        ids.append(value)
    if not ids:
        return False, 'Select at least one test to reject.'
    reason = (request.POST.get('reject_reason') or '').strip()
    if not reason:
        return False, 'Enter a reason for result rejection.'
    ok = 0
    errors = []
    for sample_id in ids:
        sample = (
            Sample.objects.select_related('order', 'centre')
            .filter(pk=sample_id)
            .first()
        )
        if sample is None:
            errors.append('A selected test could not be found.')
            continue
        try:
            require(request.user, sample.centre, 'can_edit')
        except (PermissionDenied, ValidationError) as exc:
            errors.append(str(exc))
            continue
        if sample.status not in ('PROCESSING', 'RESULT_ENTERED'):
            errors.append(f'{sample.sample_id} is not waiting for result entry.')
            continue
        try:
            result = sample.result
        except ObjectDoesNotExist:
            result = None
        if result is not None and result.status != 'DRAFT':
            errors.append(f'{sample.sample_id} has already left result entry.')
            continue
        membership = sample.batch_memberships.select_related('batch').order_by('-created_at').first()
        if membership is None:
            errors.append(f'{sample.sample_id} is not on a department batch.')
            continue
        try:
            with transaction.atomic():
                if result is not None:
                    result.reviews.all().delete()
                    result.values.all().delete()
                    result.delete()
                now = timezone.now()
                for record in sample.processing_records.filter(completed_at__isnull=True):
                    record.completed_at = now
                    record.notes = (f'{record.notes}\nReturned to department receiving.').strip()
                    record.save(update_fields=['completed_at', 'notes', 'updated_at'])
                _return_order_to_department_receive(sample.order, request.user, reason)
                set_status(sample, request, 'BATCHED', 'RESULT_ENTRY_REJECTED', reason)
                membership.receive_disposition = 'PENDING'
                membership.remarks = reason[:255]
                membership.save(update_fields=['receive_disposition', 'remarks', 'updated_at'])
                batch = membership.batch
                if batch.status not in ('DISPATCHED', 'RECEIVED'):
                    batch.status = 'RECEIVED'
                    batch.save(update_fields=['status', 'updated_at'])
            ok += 1
        except Exception as exc:
            errors.append(f'{sample.sample_id}: {exc}')
    if ok and not errors:
        return True, f'{ok} test(s) returned to Department Receiving.'
    if ok and errors:
        return False, f'Returned {ok} test(s). Others were not returned: {errors[0]}'
    return False, errors[0] if errors else 'Could not reject the selected tests.'


def _build_entry_context(request, samples, centre_rows):
    """Result-entry workbench: filtered worklist plus multi-select parameter panels."""
    from django.utils.dateparse import parse_date
    from urllib.parse import urlencode

    from integrations.models import Analyzer
    from laboratory.models import ResultTemplate, ServiceGroup
    from patients.models import CHANNEL_CHOICES
    from referrals.models import ReferralAttribution

    filters = _entry_filters(request)
    filters['evisit'] = (request.GET.get('evisit') or '').strip()
    # Accept at Department Receiving starts processing and opens Result Entry —
    # no separate Complete processing gate. The desk shows one patient's tests.
    ready = samples.filter(status__in=['PROCESSING', 'RESULT_ENTERED']).select_related(
        'order__visit__patient', 'order__visit__centre', 'order__visit__client',
        'order__test__service_group', 'order__stat', 'centre',
    )
    if filters['egroup'].isdigit():
        ready = ready.filter(order__test__service_group_id=int(filters['egroup']))
    start = parse_date(filters['efrom'])
    end = parse_date(filters['eto'])
    if start:
        ready = ready.filter(collected_at__date__gte=start)
    if end:
        ready = ready.filter(collected_at__date__lte=end)
    if filters['eloc']:
        ready = ready.filter(centre_id=filters['eloc'])
    if filters['echannel']:
        ready = ready.filter(order__visit__referral_source=filters['echannel'])
    ready = _entry_chip(ready, filters['elist'])
    pending_patients = _entry_pending_patients(ready.order_by('-updated_at', 'sample_id'))

    visit = None
    if filters['evisit']:
        from uuid import UUID
        try:
            UUID(str(filters['evisit']))
            evisit_ok = True
        except (TypeError, ValueError, AttributeError):
            evisit_ok = False
        held = ready.filter(order__visit_id=filters['evisit']).order_by('-updated_at').first() if evisit_ok else None
        if held is not None:
            visit_text = (held.order.visit.visit_id or '').lower()
            evid = filters['evid'].lower()
            evid_ok = not evid or evid in visit_text
            esid_ok = (
                not filters['esid']
                or ready.filter(order__visit_id=filters['evisit'], sample_id__icontains=filters['esid']).exists()
            )
            etest_ok = (
                not filters['etest']
                or ready.filter(
                    order__visit_id=filters['evisit'], order__test__name__icontains=filters['etest'],
                ).exists()
            )
            if evid_ok and esid_ok and etest_ok:
                visit = held.order.visit
    if visit is None:
        narrowed = ready
        if filters['evid']:
            narrowed = narrowed.filter(order__visit__visit_id__icontains=filters['evid'])
        if filters['esid']:
            narrowed = narrowed.filter(sample_id__icontains=filters['esid'])
        if filters['etest']:
            narrowed = narrowed.filter(order__test__name__icontains=filters['etest'])
        picked = narrowed.order_by('-updated_at').first() or ready.order_by('-updated_at').first()
        visit = picked.order.visit if picked is not None else None

    visit_samples = []
    if visit is not None:
        filters['evisit'] = str(visit.pk)
        visit_qs = ready.filter(order__visit=visit)
        if filters['esid'] and visit_qs.filter(sample_id__icontains=filters['esid']).exists():
            visit_qs = visit_qs.filter(sample_id__icontains=filters['esid'])
        if filters['etest'] and visit_qs.filter(order__test__name__icontains=filters['etest']).exists():
            visit_qs = visit_qs.filter(order__test__name__icontains=filters['etest'])
        visit_samples = list(visit_qs.order_by('order__test__name', 'sample_id'))

    selected_ids = list(filters['emulti'])
    visit_ids = {str(sample.pk) for sample in visit_samples}
    selected_ids = [sid for sid in selected_ids if sid in visit_ids]
    selected_rows = [sample for sample in visit_samples if str(sample.pk) in set(selected_ids)]
    selected_ids = [str(sample.pk) for sample in selected_rows]
    filters['emulti'] = selected_ids
    filters['esel'] = selected_ids[0] if selected_ids else ''
    for sample in visit_samples:
        sample.tat_label = _tat_label(sample)
        sample.result_row = _result_of(sample)
        sample.is_entry_selected = str(sample.pk) in set(selected_ids)

    entry_patient = None
    if visit is not None:
        patient = visit.patient
        doctor = ''
        attribution = ReferralAttribution.objects.select_related('doctor').filter(visit=visit).first()
        if attribution and attribution.doctor_id:
            doctor = str(attribution.doctor)
        entry_patient = {
            'uhid': patient.uhid,
            'name': f'{patient.first_name} {patient.last_name}'.strip(),
            'sex': patient.get_sex_display() if patient.sex else '',
            'age': _age_label(patient),
            'mobile': f'{patient.phone_country_code} {patient.phone_number}'.strip(),
            'visit_id': visit.visit_id,
            'visit_date': visit.created_at,
            'client': (visit.client.name if visit.client_id else visit.client_name) or '',
            'channel': visit.get_referral_source_display(),
            'centre': visit.centre.name,
            'doctor': doctor,
            'client_phone': (visit.client.phone if visit.client_id else '') or '',
        }

    work = None
    if selected_rows:
        focus = selected_rows[0]
        preferred = None
        if filters['etemplate'].isdigit():
            preferred = ResultTemplate.objects.filter(
                pk=int(filters['etemplate']), test=focus.order.test, is_active=True,
            ).first()
        panels = []
        for index, sample in enumerate(selected_rows):
            pref = preferred if index == 0 else None
            panels.append(_entry_panel_for_sample(sample, preferred_template=pref))
        work = {
            'sample': focus,
            'panels': panels,
            'selected_ids': selected_ids,
            'template': panels[0]['template'] if panels else None,
            'fields': panels[0]['fields'] if panels else [],
            'templates': panels[0]['templates'] if panels else [],
            'analyzers': list(Analyzer.objects.filter(centre=focus.centre, is_active=True).order_by('name')),
            'patient': entry_patient,
            'narrative': panels[0]['narrative'] if panels else '',
            'remarks': panels[0]['remarks'] if panels else '',
            'instrument_name': panels[0]['instrument_name'] if panels else '',
        }

    pick_base = {
        'stage': 'entry',
        'elist': filters['elist'],
        'esid': filters['esid'],
        'egroup': filters['egroup'],
        'etest': filters['etest'],
        'efrom': filters['efrom'],
        'eto': filters['eto'],
        'eloc': filters['eloc'],
        'echannel': filters['echannel'],
    }
    pick_base = {k: v for k, v in pick_base.items() if v}
    for row in pending_patients:
        row['href'] = '?' + urlencode({**pick_base, 'evisit': row['visit_pk']})
        row['is_current'] = bool(visit and row['visit_pk'] == str(visit.pk))

    base_filter = dict(pick_base)
    if filters.get('evisit'):
        base_filter['evisit'] = filters['evisit']
    if filters['evid']:
        base_filter['evid'] = filters['evid']
    return {
        'entry_samples': visit_samples,
        'entry_pending': pending_patients,
        'entry_patient': entry_patient,
        'entry_filters': filters,
        'entry_work': work,
        'entry_groups': ServiceGroup.objects.order_by('name'),
        'entry_centres': centre_rows,
        'entry_channels': CHANNEL_CHOICES,
        'entry_base_qs': urlencode(base_filter),
        'entry_flags': [
            ('', '—'),
            ('NORMAL', 'N'),
            ('LOW', 'L'),
            ('HIGH', 'H'),
            ('CRITICAL_LOW', 'CL'),
            ('CRITICAL_HIGH', 'CH'),
        ],
    }


def _build_review_context(request, results, centre_rows):
    """First Review desk: filtered services worklist + visit-scoped parameter grid."""
    from django.db.models import Q
    from django.utils.dateparse import parse_date

    from laboratory.models import ServiceGroup
    from laboratory.templates_svc import entry_fields_for_sample
    from patients.models import CHANNEL_CHOICES
    from referrals.models import ReferralAttribution

    filters = _review_filters(request)
    base = results.filter(status__in=['DRAFT', 'SUBMITTED']).select_related(
        'sample__centre', 'sample__order__test__service_group', 'sample__order__stat',
        'sample__order__visit__patient', 'sample__order__visit__centre', 'sample__order__visit__client',
        'sample__collected_by', 'entered_by', 'held_by',
    ).prefetch_related('values__parameter')

    queue = base
    if filters['rvid']:
        queue = queue.filter(sample__order__visit__visit_id__icontains=filters['rvid'])
    if filters['rsid']:
        queue = queue.filter(sample__sample_id__icontains=filters['rsid'])
    if filters['rgroup'].isdigit():
        queue = queue.filter(sample__order__test__service_group_id=int(filters['rgroup']))
    if filters['rtest']:
        queue = queue.filter(sample__order__test__name__icontains=filters['rtest'])
    start = parse_date(filters['rfrom'])
    end = parse_date(filters['rto'])
    if start:
        queue = queue.filter(Q(sample__collected_at__date__gte=start) | Q(entered_at__date__gte=start))
    if end:
        queue = queue.filter(Q(sample__collected_at__date__lte=end) | Q(entered_at__date__lte=end))
    if filters['rloc']:
        queue = queue.filter(sample__centre_id=filters['rloc'])
    if filters['rchannel']:
        queue = queue.filter(sample__order__visit__referral_source=filters['rchannel'])
    if filters['rcollector']:
        queue = queue.filter(
            Q(sample__collected_by__username__icontains=filters['rcollector'])
            | Q(sample__collected_by__first_name__icontains=filters['rcollector'])
            | Q(sample__collected_by__last_name__icontains=filters['rcollector'])
            | Q(sample__collected_by__staff_id__icontains=filters['rcollector'])
        )
    if filters['rstat']:
        queue = queue.filter(sample__order__stat__name__icontains='stat')

    chip = filters['rlist']
    if chip == 'holds':
        queue = queue.filter(on_hold=True)
    elif chip == 'skipped':
        queue = queue.filter(review_skipped=True)
    elif chip == 'draft':
        queue = queue.filter(status='DRAFT', on_hold=False, review_skipped=False)
    elif chip == 'submitted':
        queue = queue.filter(status='SUBMITTED', on_hold=False, review_skipped=False)
    else:
        # Active queue: not held, not skipped.
        queue = queue.filter(on_hold=False, review_skipped=False)

    queue = queue.order_by('-updated_at')
    page = paginate(request, queue, 'rpage')
    for row in page.object_list:
        row.tat_label = _tat_label(row.sample)
        row.has_critical = any((v.flag or '').startswith('CRITICAL') for v in row.values.all())
        row.has_abnormal = any((v.flag or '') in ('LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH') for v in row.values.all())

    selected = None
    if filters['rsel']:
        from django.core.exceptions import ValidationError
        try:
            selected = base.filter(pk=filters['rsel']).first()
        except (ValidationError, ValueError):
            selected = None
    if selected is None and page.object_list:
        selected = page.object_list[0]

    work = None
    if selected is not None:
        visit = selected.sample.order.visit
        patient = visit.patient
        doctor = ''
        attribution = ReferralAttribution.objects.select_related('doctor').filter(visit=visit).first()
        if attribution and attribution.doctor_id:
            doctor = str(attribution.doctor)
        siblings = list(
            base.filter(sample__order__visit=visit)
            .filter(Q(pk=selected.pk) | Q(on_hold=False, review_skipped=False) | Q(on_hold=True))
            .order_by('sample__order__test__name', 'sample__sample_id')
        )
        # Prefer showing active + currently selected held item for the visit.
        if selected.on_hold or selected.review_skipped:
            if selected not in siblings:
                siblings.insert(0, selected)
        panels = []
        critical_at = None
        for result in siblings:
            template, fields = entry_fields_for_sample(result.sample, result.template)
            saved = {row.parameter_id: row for row in result.values.all()}
            for field in fields:
                row = saved.get(field['parameter'].pk)
                flag = row.flag if row else ''
                field['saved_value'] = row.value if row else ''
                field['value_html'] = _rich_result_html(field['saved_value'])
                field['saved_flag'] = flag
                field['saved_comment'] = row.comment if row else ''
                field['saved_show'] = row.show_on_report if row else field['include_in_report']
                field['reference_text'] = (row.reference_display if row and row.reference_display else field.get('reference_display') or '')
                field['alarm'] = 'CRITICAL' if (flag or '').startswith('CRITICAL') else ''
                field['is_abnormal'] = flag in ('LOW', 'HIGH', 'CRITICAL_LOW', 'CRITICAL_HIGH')
                if field['alarm'] and (critical_at is None or result.updated_at > critical_at):
                    critical_at = result.updated_at
            panels.append({
                'result': result,
                'sample': result.sample,
                'template': template,
                'fields': fields,
                'editable': result.status == 'DRAFT' and not result.on_hold,
                'can_approve': result.status == 'SUBMITTED' and not result.on_hold,
                'can_submit': result.status == 'DRAFT' and not result.on_hold,
            })
        work = {
            'focus': selected,
            'panels': panels,
            'patient': {
                'uhid': patient.uhid,
                'name': f'{patient.first_name} {patient.last_name}'.strip().upper(),
                'title': getattr(patient, 'title', '') or '',
                'sex': patient.get_sex_display() if patient.sex else '',
                'age': _age_label(patient),
                'mobile': f'{patient.phone_country_code} {patient.phone_number}'.strip(),
                'visit_id': visit.visit_id,
                'visit_date': visit.created_at,
                'client': (visit.client.name if visit.client_id else visit.client_name) or '',
                'channel': visit.get_referral_source_display(),
                'centre': visit.centre.name,
                'doctor': doctor,
                'ward': getattr(visit, 'ward_name', '') or getattr(visit, 'ward', '') or '',
            },
            'narrative': selected.narrative or '',
            'remarks': selected.remarks or '',
            'critical_at': critical_at,
            'filter_qs': _review_filter_qs(filters),
        }

    holds = base.filter(on_hold=True).order_by('-hold_at', '-updated_at')[:20]
    return {
        'review_results': page,
        'review_filters': filters,
        'review_work': work,
        'review_holds': holds,
        'review_hold_count': base.filter(on_hold=True).count(),
        'review_groups': ServiceGroup.objects.order_by('name'),
        'review_centres': centre_rows,
        'review_channels': CHANNEL_CHOICES,
        'review_flags': [
            ('', '—'),
            ('NORMAL', 'N'),
            ('LOW', 'L'),
            ('HIGH', 'H'),
            ('CRITICAL_LOW', 'CL'),
            ('CRITICAL_HIGH', 'CH'),
        ],
        'review_clear_href': '?stage=review',
        'review_filter_qs': _review_filter_qs(filters),
    }


def build_laboratory_context(request):
    from core.access import LAB_STAGE_LABELS, allowed_lab_stages

    user = request.user
    allowed_stages = allowed_lab_stages(user)
    visible_stages = [row for row in LAB_STAGES if row[0] in allowed_stages]
    requested = (request.GET.get('stage') or '').strip().lower()
    stage_notice = ''
    if requested and requested not in {key for key, *_ in LAB_STAGES}:
        stage = visible_stages[0][0] if visible_stages else ''
    elif requested and requested not in allowed_stages:
        stage = visible_stages[0][0] if visible_stages else ''
        stage_notice = (
            f'You do not have access to Laboratory · {LAB_STAGE_LABELS.get(requested, requested)}. '
            'Showing a stage you are allowed to open.'
        )
    elif requested:
        stage = requested
    else:
        stage = visible_stages[0][0] if visible_stages else ''
    centre_ids = user.centre_access.filter(can_view=True, centre__is_active=True).values_list('centre_id', flat=True)
    samples = settled(
        Sample.objects.select_related(
            'centre', 'order__test', 'order__test__service_group', 'order__stat',
            'order__test__default_template', 'order__visit__patient', 'order__visit__centre', 'collected_by',
        ).prefetch_related(
            'order__test__parameters__reference_ranges',
            'order__test__default_template__fields__parameter',
            'order__test__result_templates__fields__parameter',
            'processing_records', 'activities',
        ),
        'lab_order_id', 'order_id',
        retain_started=True,
    )
    batches = SampleBatch.objects.select_related('centre', 'created_by', 'received_by').prefetch_related('items__sample')
    results = settled(
        LabResult.objects.select_related(
            'sample__centre', 'sample__order__test', 'sample__order__stat', 'sample__order__visit__patient',
            'entered_by', 'reviewed_by', 'authenticated_by',
        ).prefetch_related('sample__order__test__parameters', 'values__parameter'),
        'lab_order_id', 'sample__order_id',
        retain_started=True,
    )
    messages = AnalyzerMessage.objects.select_related('analyzer', 'sample').filter(status__in=['PARSED', 'PENDING_REVIEW', 'MAPPED'])
    if not user.is_superuser:
        samples = samples.filter(centre_id__in=centre_ids)
        batches = batches.filter(centre_id__in=centre_ids)
        results = results.filter(sample__centre_id__in=centre_ids)
        messages = messages.filter(analyzer__centre_id__in=centre_ids)

    collected = samples.filter(status='COLLECTED').order_by('-collected_at')
    centres = UserCentreAccess.objects.filter(user=user, can_edit=True, centre__is_active=True).select_related('centre')
    if user.is_superuser:
        from core.models import Centre
        centre_rows = list(Centre.objects.filter(is_active=True).order_by('name'))
    else:
        centre_rows = [row.centre for row in centres]
    batch_centre = (request.GET.get('centre') or '').strip()
    if batch_centre:
        collected = collected.filter(centre_id=batch_centre)
    elif centre_rows:
        batch_centre = str(centre_rows[0].pk)
        collected = collected.filter(centre_id=batch_centre)

    from laboratory.models import QcMaterial, QcRun
    from laboratory.tat import tat_dashboard_payload
    qc_materials = QcMaterial.objects.filter(is_active=True).select_related('centre', 'test')
    if not user.is_superuser:
        qc_materials = qc_materials.filter(centre__user_access__user=user, centre__user_access__can_view=True).distinct()
    recent_qc = QcRun.objects.filter(material__in=qc_materials).select_related('material', 'parameter').order_by('-run_at')[:20]

    sample_counts = {status: samples.filter(status=status).count() for status, _label in Sample.STATUS_CHOICES}
    # Batch Receiving = cross-centre inbound only. Department Receiving = same-centre only.
    waiting_membership = dict(
        status='BATCHED',
        batch_memberships__batch__status__in=['DISPATCHED', 'RECEIVED'],
    )
    cross_waiting = samples.filter(**waiting_membership).filter(_cross_centre_sample_q()).distinct().count()
    same_waiting = samples.filter(**waiting_membership).filter(_same_centre_sample_q()).distinct().count()
    stage_counts = {
        'batch': sample_counts.get('COLLECTED', 0),
        'receive': cross_waiting,
        'process': same_waiting,
        'entry': samples.filter(status='PROCESSING').count() + sample_counts.get('RESULT_ENTERED', 0),
        'review': results.filter(
            status__in=['DRAFT', 'SUBMITTED'], on_hold=False, review_skipped=False,
        ).count(),
        'auth': results.filter(status='REVIEWED', auth_on_hold=False, auth_skipped=False).count(),
        'release': results.filter(status='AUTHENTICATED').count(),
        'overview': samples.exclude(status__in=['RELEASED', 'CANCELLED', 'REJECTED', 'SUPERSEDED']).count(),
    }

    from core.result_control import user_can_open_dispatch, user_can_open_modify
    from laboratory.discipline_desks import enabled_discipline_desks
    ctx = {
        'can_modify_result': user_can_open_modify(user),
        'can_dispatch': user_can_open_dispatch(user),
        'discipline_desks': enabled_discipline_desks(user),
        'lab_stages': visible_stages,
        'lab_stages_all': LAB_STAGES,
        'allowed_lab_stages': sorted(allowed_stages),
        'active_stage': stage,
        'stage_counts': stage_counts,
        'sample_counts': sample_counts,
        'batch_centres': centre_rows,
        'batch_centre': batch_centre,
        'tat_summary': tat_dashboard_payload(user, scan=False) if 'overview' in allowed_stages else {},
        'qc_materials': qc_materials[:30] if 'overview' in allowed_stages else [],
        'recent_qc_runs': recent_qc if 'overview' in allowed_stages else [],
        'analyzer_messages': (
            paginate(request, messages.order_by('-received_at'), 'apage')
            if 'overview' in allowed_stages else None
        ),
        'lab_stage_denied': not bool(visible_stages),
        'lab_stage_notice': stage_notice,
        'open_batch_report': request.session.pop('lab_open_report', ''),
    }

    if not stage or stage not in allowed_stages:
        return ctx
    if stage == 'batch':
        ctx.update(_build_batch_generation_context(request, collected, batches, centre_rows, batch_centre))
        ctx.update(_build_receiving_history_context(request, samples, stage='batch'))
    elif stage == 'receive':
        ctx.update(_build_batch_receiving_context(request, batches))
        ctx.update(_build_receiving_history_context(request, samples, stage='receive'))
    elif stage == 'process':
        ctx.update(_build_department_receiving_context(request, batches, samples))
        ctx.update(_build_receiving_history_context(request, samples, stage='process'))
    elif stage == 'entry':
        ctx.update(_build_entry_context(request, samples, centre_rows))
    elif stage == 'review':
        ctx.update(_build_review_context(request, results, centre_rows))
    elif stage == 'auth':
        ctx.update(_build_auth_context(request, results, centre_rows))
    elif stage == 'release':
        from billing.eligibility import sibling_workflow_release_blockers
        release_page = paginate(
            request,
            results.filter(status='AUTHENTICATED').order_by('-authenticated_at'),
            'rpage',
        )
        for row in release_page.object_list:
            row.sibling_blockers = sibling_workflow_release_blockers(row)
            row.partial_confirm_message = (
                ' '.join(row.sibling_blockers)
                + ' Release this ready result anyway and leave unfinished test(s) for later?'
            ) if row.sibling_blockers else ''
        ctx['release_results'] = release_page
        ctx['recent_released'] = results.filter(status__in=['RELEASED', 'AMENDED']).order_by('-released_at')[:15]
    elif stage == 'overview':
        recent_activity = SampleActivity.objects.select_related(
            'sample', 'performed_by', 'sample__order__test',
        )
        if not user.is_superuser:
            recent_activity = recent_activity.filter(sample__centre_id__in=centre_ids)
        ctx['recent_activity'] = recent_activity.order_by('-created_at')[:40]
        ctx['pending_results'] = results.filter(status__in=['DRAFT', 'SUBMITTED', 'REVIEWED', 'AUTHENTICATED']).order_by('-created_at')[:30]

    return ctx


def _vacutainer_tone(name):
    text = (name or '').lower()
    if any(token in text for token in ('yellow', 'gold', 'sst', 'gel')):
        return 'yellow'
    if any(token in text for token in ('lavender', 'purple', 'edta')):
        return 'lavender'
    if any(token in text for token in ('blue', 'citrate')):
        return 'blue'
    if any(token in text for token in ('green', 'heparin')):
        return 'green'
    if any(token in text for token in ('red', 'plain', 'clot')):
        return 'red'
    if any(token in text for token in ('grey', 'gray', 'fluoride')):
        return 'grey'
    return ''


def _preview_batch_code(centre):
    from core.models import SequenceCounter
    if centre is None:
        return ''
    counter = SequenceCounter.objects.filter(key=f'batch-{centre.code}').first()
    next_value = (counter.value + 1) if counter else 1
    return f'{centre.code}-B{next_value:07d}'


def _build_batch_generation_context(request, collected, batches, centre_rows, batch_centre):
    """Desk context for Batch Generation — collected samples ready to batch at one centre."""
    from urllib.parse import urlencode

    from django.db.models import Q
    from django.utils import timezone
    from django.utils.dateparse import parse_date

    from laboratory.models import ServiceGroup

    query = (request.GET.get('q') or request.GET.get('sample_id') or '').strip()
    visit_id = (request.GET.get('vid') or '').strip()
    date_from = (request.GET.get('from') or '').strip()
    date_to = (request.GET.get('to') or '').strip()
    service_group = (request.GET.get('service_group') or '').strip()
    view = (request.GET.get('view') or '').strip().lower()
    if view not in ('', 'grid'):
        view = ''
    start = parse_date(date_from)
    end = parse_date(date_to)

    queue = collected.select_related(
        'centre',
        'order__test__service_group',
        'order__stat',
        'order__visit__patient',
        'order__visit__centre',
        'collected_by',
    )
    if query:
        queue = queue.filter(
            Q(sample_id__icontains=query)
            | Q(order__visit__visit_id__icontains=query)
            | Q(order__visit__patient__first_name__icontains=query)
            | Q(order__visit__patient__last_name__icontains=query)
            | Q(order__visit__patient__uhid__icontains=query)
            | Q(order__test__name__icontains=query)
            | Q(order__test__code__icontains=query)
        )
    if visit_id:
        queue = queue.filter(order__visit__visit_id__icontains=visit_id)
    if start:
        queue = queue.filter(collected_at__date__gte=start)
    if end:
        queue = queue.filter(collected_at__date__lte=end)
    if service_group:
        queue = queue.filter(
            Q(order__test__service_group__name__icontains=service_group)
            | Q(order__test__department__icontains=service_group)
        )

    selected_centre = None
    if batch_centre:
        selected_centre = next((c for c in centre_rows if str(c.pk) == str(batch_centre)), None)
    if selected_centre is None and len(centre_rows) == 1:
        selected_centre = centre_rows[0]
        batch_centre = str(selected_centre.pk)

    filters = {}
    if query:
        filters['q'] = query
    if visit_id:
        filters['vid'] = visit_id
    if date_from:
        filters['from'] = date_from
    if date_to:
        filters['to'] = date_to
    if service_group:
        filters['service_group'] = service_group
    if batch_centre:
        filters['centre'] = batch_centre
    filter_qs = urlencode(filters)
    clear_params = {'stage': 'batch'}
    grid_params = {'stage': 'batch', 'view': 'grid', **filters}

    pending_count = queue.count()
    collected_page = paginate(request, queue.order_by('-collected_at', 'sample_id'), 'cpage')
    desk_rows = []
    for sample in collected_page:
        order = sample.order
        _decorate_order(order)
        patient = order.visit.patient
        desk_rows.append({
            'sample': sample,
            'order': order,
            'patient_name': f'{patient.first_name} {patient.last_name}'.strip().upper(),
            'age': _age_text(patient),
            'sex': (patient.sex or '').strip(),
            'uhid': patient.uhid or '',
            'visit_id': order.visit.visit_id,
            'vacutainer': order.desk_vacutainer,
            'vac_tone': _vacutainer_tone(order.desk_vacutainer),
            'specimen': sample.specimen_type or order.desk_specimen or '',
            'group': order.desk_group or (order.test.department or ''),
            'collected_at': sample.collected_at,
            'is_recollection': bool(sample.recollection_of_id),
            'centre': sample.centre,
        })

    service_groups = list(
        ServiceGroup.objects.filter(is_active=True).order_by('name').values_list('name', flat=True)
    )
    open_batches = batches.filter(status='OPEN').order_by('-created_at')
    return {
        'batch_desk': True,
        'desk_rows': desk_rows,
        'collected_samples': collected_page,
        'recent_batches': paginate(request, batches.order_by('-created_at'), 'bpage'),
        'open_batches': paginate(request, open_batches, 'opage'),
        'pending_vac_count': pending_count,
        'batch_preview_code': _preview_batch_code(selected_centre),
        'batch_date': timezone.localdate(),
        'selected_centre': selected_centre,
        'batch_centre': batch_centre,
        'search_query': query,
        'visit_filter': visit_id,
        'date_from': date_from,
        'date_to': date_to,
        'service_group': service_group,
        'service_groups': service_groups,
        'desk_view': view,
        'filter_qs': filter_qs,
        'clear_href': '?' + urlencode(clear_params),
        'grid_href': '?' + urlencode(grid_params),
    }


def _build_batch_receiving_context(request, batches):
    """Inbound desk: only tubes whose processing centre ≠ registration centre."""
    from urllib.parse import urlencode

    from django.db.models import Count, Q
    from django.utils.dateparse import parse_date

    query = (request.GET.get('q') or '').strip()
    date_from = (request.GET.get('from') or '').strip()
    date_to = (request.GET.get('to') or '').strip()
    service_group = (request.GET.get('service_group') or '').strip()
    batch_key = (request.GET.get('batch') or request.GET.get('batch_code') or '').strip()
    view = (request.GET.get('view') or '').strip().lower()
    if view not in ('', 'grid'):
        view = ''
    start = parse_date(date_from)
    end = parse_date(date_to)

    # Only batches that carry at least one cross-centre tube.
    queue = _batches_with_cross_centre_samples(
        batches.filter(status__in=['DISPATCHED', 'RECEIVED']),
    ).annotate(sample_count=Count('items', distinct=True))
    if start:
        queue = queue.filter(Q(dispatched_at__date__gte=start) | Q(created_at__date__gte=start))
    if end:
        queue = queue.filter(Q(dispatched_at__date__lte=end) | Q(created_at__date__lte=end))
    if query:
        queue = queue.filter(
            Q(batch_code__icontains=query)
            | Q(department__icontains=query)
            | Q(centre__name__icontains=query)
            | Q(centre__code__icontains=query)
            | Q(items__sample__sample_id__icontains=query)
            | Q(items__sample__order__visit__patient__first_name__icontains=query)
            | Q(items__sample__order__visit__patient__last_name__icontains=query)
            | Q(items__sample__order__visit__patient__uhid__icontains=query)
        ).distinct()
    if service_group:
        queue = queue.filter(
            Q(items__sample__order__test__service_group__name__icontains=service_group)
            | Q(department__icontains=service_group)
        ).distinct()

    # Batches that still have cross-centre BATCHED tubes waiting.
    from django.db.models import F
    actionable = queue.filter(
        items__sample__status='BATCHED',
    ).exclude(
        items__sample__order__visit__centre_id=F('items__sample__centre_id'),
    ).distinct()

    browse = (request.GET.get('browse') or '') == '1'
    selected = None
    if batch_key:
        selected = _find_batch(queue, batch_key, fallback=_batches_with_cross_centre_samples(batches))
    elif not query and not browse:
        selected = (
            actionable.filter(status='DISPATCHED').order_by('-dispatched_at', '-created_at').first()
            or actionable.order_by('-dispatched_at', '-received_at', '-created_at').first()
        )

    desk_rows = []
    pending_count = 0
    scanned_count = 0
    service_groups = sorted({
        name for name in queue.filter(status='DISPATCHED').values_list(
            'items__sample__order__test__service_group__name', flat=True,
        ) if name
    })

    if selected is not None:
        items = (
            selected.items.select_related(
                'sample__centre',
                'sample__order__test__service_group',
                'sample__order__stat',
                'sample__order__visit__patient',
                'sample__order__visit__centre',
            ).order_by('sample__sample_id')
        )
        for item in items:
            sample = item.sample
            if not _is_cross_centre_sample(sample):
                continue
            order = sample.order
            _decorate_order(order)
            patient = order.visit.patient
            disposition = item.receive_disposition or 'PENDING'
            is_pending = sample.status == 'BATCHED' and disposition in ('PENDING', 'SCANNED', '')
            is_scanned = bool(item.scanned_at) or disposition in ('SCANNED', 'ACCEPTED')
            if is_pending:
                pending_count += 1
            if is_scanned or disposition == 'ACCEPTED':
                scanned_count += 1
            desk_rows.append({
                'item': item,
                'sample': sample,
                'order': order,
                'patient_name': f'{patient.first_name} {patient.last_name}'.strip(),
                'age': _age_text(patient),
                'sex': (patient.sex or '').strip(),
                'uhid': patient.uhid or '',
                'vacutainer': order.desk_vacutainer,
                'vac_tone': _vacutainer_tone(order.desk_vacutainer),
                'specimen': sample.specimen_type or order.desk_specimen or '',
                'group': order.desk_group or selected.department,
                'disposition': disposition,
                'reg_centre': order.visit.centre.name if order.visit.centre_id else '',
                'proc_centre': sample.centre.name if sample.centre_id else '',
                'editable': sample.status == 'BATCHED' and selected.status in ('DISPATCHED', 'RECEIVED'),
                'collected_at': sample.collected_at,
            })

    filters = {}
    if query:
        filters['q'] = query
    if date_from:
        filters['from'] = date_from
    if date_to:
        filters['to'] = date_to
    if service_group:
        filters['service_group'] = service_group
    filter_qs = urlencode(filters)
    clear_params = {'stage': 'receive', **filters}
    grid_params = {'stage': 'receive', 'view': 'grid', **filters}
    if selected is not None:
        grid_params['batch'] = str(selected.pk)

    pending_batches = actionable.order_by('-dispatched_at', '-received_at', '-created_at')
    return {
        'open_batches': paginate(request, queue.order_by('-created_at'), 'bpage'),
        'pending_batches': paginate(request, pending_batches, 'ppage'),
        'receive_desk': True,
        'selected_batch': selected,
        'desk_rows': desk_rows,
        'pending_vac_count': pending_count if selected else Sample.objects.filter(
            status='BATCHED',
            batch_memberships__batch__in=pending_batches,
        ).filter(_cross_centre_sample_q()).distinct().count(),
        'scanned_vac_count': scanned_count,
        'search_query': query,
        'date_from': date_from,
        'date_to': date_to,
        'service_group': service_group,
        'service_groups': service_groups,
        'desk_view': view,
        'filter_qs': filter_qs,
        'clear_href': '?' + urlencode(clear_params),
        'grid_href': '?' + urlencode(grid_params),
        'receive_editable': bool(selected and any(row['editable'] for row in desk_rows)),
    }


def _sex_label(value):
    text = (value or '').strip()
    folded = text.upper()
    if folded in ('M', 'MALE'):
        return 'Male'
    if folded in ('F', 'FEMALE'):
        return 'Female'
    return text


def _age_short(patient):
    text = _age_text(patient)
    if text.endswith(' Year') or text.endswith(' Years'):
        return f'{text.split()[0]} Y(s)'
    return text


def _find_batch(queryset, batch_key, *, fallback=None):
    """Resolve a batch by UUID pk or human batch code (e.g. NWS-B0000003)."""
    from uuid import UUID

    from django.db.models import Q

    key = (batch_key or '').strip()
    if not key:
        return None
    try:
        UUID(str(key))
    except (TypeError, ValueError, AttributeError):
        match = queryset.filter(batch_code__iexact=key).first()
        if match is None and fallback is not None:
            match = fallback.filter(batch_code__iexact=key).first()
        return match
    match = queryset.filter(Q(pk=key) | Q(batch_code__iexact=key)).first()
    if match is None and fallback is not None:
        match = fallback.filter(Q(pk=key) | Q(batch_code__iexact=key)).first()
    return match


def _build_department_receiving_context(request, batches, samples):
    """Department receiving desk: accept, hold, missing, or reject tubes on a dispatched batch."""
    from urllib.parse import urlencode

    from django.db.models import Count, Q
    from django.utils.dateparse import parse_date

    from laboratory.models import ServiceGroup

    query = (request.GET.get('q') or request.GET.get('sample_id') or '').strip()
    date_from = (request.GET.get('from') or '').strip()
    date_to = (request.GET.get('to') or '').strip()
    service_group = (request.GET.get('service_group') or '').strip()
    centre_key = (request.GET.get('centre') or '').strip()
    batch_key = (request.GET.get('batch') or request.GET.get('batch_code') or '').strip()
    hold_bills = (request.GET.get('hold_bills') or '') in ('1', 'on', 'true')
    browse = (request.GET.get('browse') or '') == '1'
    view = (request.GET.get('view') or '').strip().lower()
    if view not in ('', 'grid'):
        view = ''
    start = parse_date(date_from)
    end = parse_date(date_to)

    # Same-centre desk only — cross-centre inbound work stays on Batch Receiving.
    queue = _batches_with_same_centre_samples(
        batches.filter(status__in=['DISPATCHED', 'RECEIVED']),
    ).annotate(sample_count=Count('items', distinct=True))
    if start:
        queue = queue.filter(Q(dispatched_at__date__gte=start) | Q(created_at__date__gte=start))
    if end:
        queue = queue.filter(Q(dispatched_at__date__lte=end) | Q(created_at__date__lte=end))
    if centre_key:
        queue = queue.filter(Q(centre_id=centre_key) | Q(centre__code__iexact=centre_key) | Q(centre__name__iexact=centre_key))
    if service_group:
        queue = queue.filter(
            Q(items__sample__order__test__service_group__name__icontains=service_group)
            | Q(department__icontains=service_group)
        ).distinct()
    if query:
        queue = queue.filter(
            Q(batch_code__icontains=query)
            | Q(items__sample__sample_id__icontains=query)
            | Q(items__sample__order__visit__visit_id__icontains=query)
            | Q(items__sample__order__visit__patient__uhid__icontains=query)
            | Q(items__sample__order__visit__patient__first_name__icontains=query)
            | Q(items__sample__order__visit__patient__last_name__icontains=query)
        ).distinct()

    from django.db.models import F
    # Batches that still have same-centre BATCHED tubes waiting.
    actionable = queue.filter(
        items__sample__status='BATCHED',
        items__sample__order__visit__centre_id=F('items__sample__centre_id'),
    ).distinct()

    selected = None
    if batch_key:
        selected = _find_batch(queue, batch_key, fallback=_batches_with_same_centre_samples(batches))
    elif not query and not browse:
        selected = (
            actionable.filter(status='DISPATCHED').order_by('-dispatched_at', '-created_at').first()
            or actionable.order_by('-dispatched_at', '-received_at', '-created_at').first()
        )

    desk_rows = []
    pending_count = 0
    scanned_count = 0
    hold_count = 0
    if selected is not None:
        items = list(
            selected.items.select_related(
                'sample__centre',
                'sample__order__test__service_group',
                'sample__order__visit__patient',
                'sample__order__visit__centre',
                'sample__collected_by',
            ).prefetch_related('sample__processing_records').order_by('sample__sample_id')
        )
        order_ids = [item.sample.order_id for item in items]
        from billing.visibility import lab_orders_blocked_for_processing
        unpaid_orders = lab_orders_blocked_for_processing(order_ids)
        for item in items:
            sample = item.sample
            if _is_cross_centre_sample(sample):
                continue
            order = sample.order
            _decorate_order(order)
            patient = order.visit.patient
            disposition = item.receive_disposition or 'PENDING'
            bill_held = order.pk in unpaid_orders
            # Any tube still BATCHED is pending work — even if disposition was left blank.
            is_pending = sample.status == 'BATCHED' and disposition not in ('ACCEPTED', 'HOLD', 'MISSING', 'REJECTED')
            is_scanned = bool(item.scanned_at) or disposition in ('SCANNED', 'ACCEPTED')
            if disposition == 'HOLD' or (hold_bills and bill_held and sample.status == 'BATCHED'):
                hold_count += 1
            elif is_pending or (sample.status == 'BATCHED' and disposition in ('PENDING', 'SCANNED', '')):
                pending_count += 1
            if is_scanned or disposition == 'ACCEPTED':
                scanned_count += 1
            # Processing clock / Batch Received On = Accept time (not batch-level stamp alone).
            accepted_at = None
            if disposition == 'ACCEPTED':
                accepted_activity = sample.activities.filter(action='DEPARTMENT_RECEIVED').order_by('created_at').first()
                accepted_at = (
                    accepted_activity.created_at if accepted_activity
                    else (item.scanned_at or selected.received_at)
                )
            else:
                accepted_at = item.scanned_at or selected.received_at
            receiver = selected.received_by
            # BATCHED tubes are always tickable (Accept / Missing / Reject / Hold).
            editable = bool(sample.status == 'BATCHED' and not (hold_bills and bill_held))
            desk_rows.append({
                'item': item,
                'sample': sample,
                'order': order,
                'patient_name': f'{patient.first_name} {patient.last_name}'.strip().upper(),
                'age': _age_short(patient),
                'sex': _sex_label(patient.sex),
                'uhid': patient.uhid or '',
                'visit_id': order.visit.visit_id,
                'vacutainer': order.desk_vacutainer,
                'vac_tone': _vacutainer_tone(order.desk_vacutainer),
                'specimen': sample.specimen_type or order.desk_specimen or '',
                'group': order.desk_group or selected.department or '',
                'disposition': disposition,
                'bill_held': bill_held,
                'editable': editable,
                'accept_locked': bool(hold_bills and bill_held and sample.status == 'BATCHED'),
                'collected_at': sample.collected_at,
                'accepted_at': accepted_at,
                'received_by': (getattr(receiver, 'staff_id', '') or getattr(receiver, 'username', '') or '') if receiver else '',
                'received_on': selected.received_at,
                'location': sample.centre.name if sample.centre_id else selected.centre.name,
            })

    filters = {'stage': 'process'}
    if query:
        filters['q'] = query
    if date_from:
        filters['from'] = date_from
    if date_to:
        filters['to'] = date_to
    if service_group:
        filters['service_group'] = service_group
    if centre_key:
        filters['centre'] = centre_key
    if hold_bills:
        filters['hold_bills'] = '1'
    if selected is not None:
        filters['batch'] = str(selected.pk)
    # Clear resets search/filters and re-opens the next pending/received batch.
    clear_href = '?stage=process'
    grid_filters = {k: v for k, v in filters.items()}
    grid_filters['view'] = '' if view == 'grid' else 'grid'
    service_groups = list(ServiceGroup.objects.filter(is_active=True).order_by('name').values_list('name', flat=True))
    centres = list(
        batches.filter(status__in=['DISPATCHED', 'RECEIVED'])
        .order_by('centre__name')
        .values_list('centre_id', 'centre__name')
        .distinct()
    )
    pending_batches = actionable.order_by('-dispatched_at', '-received_at', '-created_at')
    recent_received = queue.filter(status='RECEIVED').exclude(
        pk__in=pending_batches.values_list('pk', flat=True),
    ).order_by('-received_at', '-created_at')
    editable_rows = [row for row in desk_rows if row['editable']]
    return {
        'dept_selected_batch': selected,
        'dept_rows': desk_rows,
        'dept_pending_count': (
            pending_count if selected
            else Sample.objects.filter(
                status='BATCHED',
                batch_memberships__batch__in=pending_batches,
            ).distinct().count()
        ),
        'dept_scanned_count': scanned_count,
        'dept_hold_count': hold_count,
        'dept_hold_bills': hold_bills,
        'dept_query': query,
        'dept_date_from': date_from,
        'dept_date_to': date_to,
        'dept_service_group': service_group,
        'dept_service_groups': service_groups,
        'dept_centre': centre_key or (str(selected.centre_id) if selected else ''),
        'dept_centres': centres,
        'dept_view': view,
        'dept_clear_href': clear_href,
        'dept_grid_href': '?' + urlencode(grid_filters),
        'dept_editable': bool(editable_rows),
        'dept_pending_batches': paginate(request, pending_batches, 'ppage'),
        'dept_recent_received': paginate(request, recent_received, 'rpage'),
        'dept_filter_qs': urlencode({k: v for k, v in filters.items() if k not in ('stage', 'batch')}),
        'dept_has_work': bool(editable_rows),
    }


def _build_receiving_history_context(request, samples, *, stage):
    """Who batched / dispatched / department-received samples, and when."""
    from django.db.models import Q
    from django.utils.dateparse import parse_date

    action_map = {
        'batch': ('BATCHED', 'DISPATCHED'),
        'receive': ('DISPATCHED', 'DEPARTMENT_RECEIVED', 'RECEIVE_HOLD', 'RECEIVE_MISSING', 'REJECTED'),
        'process': ('DEPARTMENT_RECEIVED', 'RECEIVE_HOLD', 'RECEIVE_MISSING', 'REJECTED', 'BATCHED', 'DISPATCHED'),
    }
    actions = action_map.get(stage, ('BATCHED', 'DISPATCHED', 'DEPARTMENT_RECEIVED'))
    query = (request.GET.get('hq') or '').strip()
    date_from = (request.GET.get('hfrom') or '').strip()
    date_to = (request.GET.get('hto') or '').strip()
    start = parse_date(date_from)
    end = parse_date(date_to)

    history = SampleActivity.objects.filter(
        action__in=actions,
        sample_id__in=samples.values_list('pk', flat=True),
    ).select_related(
        'sample', 'sample__centre', 'sample__order__test', 'sample__order__visit__patient', 'performed_by',
    )
    if query:
        history = history.filter(
            Q(sample__sample_id__icontains=query)
            | Q(note__icontains=query)
            | Q(performed_by__username__icontains=query)
            | Q(performed_by__first_name__icontains=query)
            | Q(performed_by__last_name__icontains=query)
            | Q(sample__order__visit__patient__uhid__icontains=query)
            | Q(sample__order__visit__patient__first_name__icontains=query)
            | Q(sample__order__visit__patient__last_name__icontains=query)
        )
    if start:
        history = history.filter(created_at__date__gte=start)
    if end:
        history = history.filter(created_at__date__lte=end)

    labels = {
        'BATCHED': 'Batch generation',
        'DISPATCHED': 'Batch dispatched',
        'DEPARTMENT_RECEIVED': 'Department received',
        'RECEIVE_HOLD': 'Receive hold',
        'RECEIVE_MISSING': 'Marked missing',
        'REJECTED': 'Rejected at receiving',
    }
    rows = []
    for row in history.order_by('-created_at')[:500]:
        actor = row.performed_by
        rows.append({
            'when': row.created_at,
            'action': row.action,
            'action_label': labels.get(row.action, row.action),
            'sample_id': row.sample.sample_id,
            'patient': f'{row.sample.order.visit.patient.first_name} {row.sample.order.visit.patient.last_name}'.strip(),
            'test': row.sample.order.test.name,
            'centre': row.sample.centre.code if row.sample.centre_id else '',
            'note': row.note or '',
            'who': (
                getattr(actor, 'get_full_name', lambda: '')()
                or getattr(actor, 'username', '')
                or getattr(actor, 'staff_id', '')
                or '—'
            ) if actor else '—',
            'from_status': row.from_status,
            'to_status': row.to_status,
        })
    return {
        'receiving_history': paginate(request, rows, 'hpage'),
        'history_query': query,
        'history_from': date_from,
        'history_to': date_to,
        'history_stage': stage,
    }
