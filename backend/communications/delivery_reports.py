"""Read handset status from Multitexter. A send acceptance is not a delivery."""
import re
from datetime import datetime

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .delivery import ProviderError, _bearer, _post_json, active_gateway, open_gateway

REPORT_KEY = 'https://app.multitexter.com/v2/app/message/report'
REPORT_PASSWORD = 'https://app.multitexter.com/v2/app/delivery-report'
FINAL_STATUSES = {'DELIVERED', 'UNDELIVERED', 'FAILED', 'REJECTED', 'EXPIRED', 'DELETED'}


def refresh_sms_delivery(notes):
    """Update SMS rows from Multitexter. Returns an error string, or ''."""
    pending = []
    for note in notes:
        if note.channel != 'SMS':
            continue
        if not str(note.provider_message_id or '').startswith('msg_'):
            continue
        if (note.delivery_status or '').upper() in FINAL_STATUSES:
            continue
        pending.append(note)
    if not pending:
        return ''
    grouped = {}
    for note in pending:
        source = _source_gateway(note)
        grouped.setdefault(source.pk if source else None, []).append(note)
    error = ''
    for source_id, group in grouped.items():
        if source_id is None:
            continue
        try:
            _refresh_group(group)
        except ProviderError as exc:
            error = str(exc)
    return error


def _source_gateway(note):
    row, platform = active_gateway(note.centre, 'SMS')
    if row is not None and row.use_organisation_account and platform is not None:
        return platform
    return row or platform


def _refresh_group(notes):
    source = _source_gateway(notes[0])
    resolved = open_gateway(source)
    if resolved is None or resolved.provider != 'multitexter':
        return
    found = {}
    references = [note.provider_reference for note in notes if note.provider_reference]
    if references:
        for item in _rows(resolved, {'msgids': ','.join(references[:50])}):
            remote = str(item.get('remotemsgid') or '')
            if remote:
                found[remote] = item
    unmatched = [note for note in notes if note.provider_reference not in found]
    catalog = _rows(resolved, {'page': 1, 'rows': 100}) if unmatched else []
    now = timezone.now()
    for note in notes:
        item = found.get(note.provider_reference) if note.provider_reference else None
        if item is None:
            item = _match(note, catalog)
        if item is None:
            note.delivery_checked_at = now
            note.save(update_fields=['delivery_checked_at', 'updated_at'])
            continue
        _apply(note, item, now)


def _rows(resolved, payload):
    if resolved.auth_mode == 'api_key':
        if not resolved.api_key:
            raise ProviderError('Save an API key before checking delivery.')
        data = _post_json(REPORT_KEY, payload, _bearer(resolved.api_key), resolved)
    else:
        if not resolved.username or not resolved.password:
            raise ProviderError('Save the Multitexter email and password before checking delivery.')
        body = dict(payload)
        body['email'] = resolved.username
        body['password'] = resolved.password
        data = _post_json(
            REPORT_PASSWORD, body,
            {'Content-Type': 'application/json', 'Accept': 'application/json'},
            resolved,
        )
    if not isinstance(data, dict):
        raise ProviderError('Multitexter returned an unexpected delivery report.')
    try:
        code = int(data.get('status'))
    except (TypeError, ValueError):
        code = None
    if code not in (None, 1):
        raise ProviderError(str(data.get('msg') or 'Multitexter did not return a delivery report.')[:240])
    rows = data.get('data')
    return rows if isinstance(rows, list) else []


def _match(note, catalog):
    best = None
    best_gap = None
    sent = note.sent_at or note.created_at
    body = (note.body or '').strip()
    for item in catalog:
        if not isinstance(item, dict) or not _same_recipient(note.recipient, item.get('recipient')):
            continue
        content = (item.get('content') or '').strip()
        if body[:40] != content[:40]:
            continue
        when = _parse_time(item.get('disptachtime') or item.get('dispatchtime'))
        gap = abs((when - sent).total_seconds()) if when and sent else 0
        if best is None or gap < best_gap:
            best = item
            best_gap = gap
    return best


def _apply(note, item, now):
    note.delivery_status = str(item.get('status') or '')[:40]
    remote = str(item.get('remotemsgid') or '')[:80]
    if remote:
        note.provider_reference = remote
    sender = str(item.get('sender_name') or '')[:11]
    if sender:
        note.sender_name = sender
    note.delivery_checked_at = now
    note.save(update_fields=[
        'delivery_status', 'provider_reference', 'sender_name', 'delivery_checked_at', 'updated_at',
    ])


def _same_recipient(left, right):
    a = re.sub(r'\D', '', left or '')
    b = re.sub(r'\D', '', right or '')
    if len(a) < 10 or len(b) < 10:
        return False
    return a[-10:] == b[-10:]


def _parse_time(value):
    text = str(value or '').strip()
    if not text:
        return None
    parsed = parse_datetime(text.replace(' ', 'T'))
    if parsed is None:
        try:
            parsed = datetime.strptime(text, '%Y-%m-%d %H:%M:%S')
        except ValueError:
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed
