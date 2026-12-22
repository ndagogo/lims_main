"""Platform delivery report: one channel at a time, with SMS status read from Multitexter."""
from django.db.models import Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from communications.delivery import ProviderError, check_balance, open_gateway
from communications.delivery_reports import refresh_sms_delivery
from communications.models import MessagingGateway, NotificationOutbox
from core.paging import paginate


def build_delivery_report_context(request):
    channel = (request.GET.get('channel') or 'SMS').upper()
    if channel not in dict(NotificationOutbox.CHANNELS):
        channel = 'SMS'
    start = parse_date(request.GET.get('start') or '')
    end = parse_date(request.GET.get('end') or '')
    query = (request.GET.get('q') or '').strip()
    rows = NotificationOutbox.objects.select_related('centre', 'visit').filter(channel=channel).order_by('-created_at')
    if start:
        rows = rows.filter(created_at__date__gte=start)
    if end:
        rows = rows.filter(created_at__date__lte=end)
    if query:
        rows = rows.filter(Q(recipient__icontains=query) | Q(body__icontains=query) | Q(sender_name__icontains=query))
    directory = paginate(request, rows, 'page')
    selected = None
    selected_id = (request.GET.get('message') or '').strip()
    if selected_id:
        selected = rows.filter(pk=selected_id).first()
    report_error = ''
    if channel == 'SMS':
        visible = list(directory.object_list)
        if selected is not None and all(row.pk != selected.pk for row in visible):
            visible.append(selected)
        report_error = refresh_sms_delivery(visible)
    balance, balance_error = ('', '')
    if channel == 'SMS':
        balance, balance_error = _balance()
    return {
        'directory': directory,
        'selected': selected,
        'channel': channel,
        'channels': NotificationOutbox.CHANNELS,
        'start': start.isoformat() if start else '',
        'end': end.isoformat() if end else '',
        'query': query,
        'balance': balance,
        'balance_error': balance_error,
        'report_error': report_error,
        'checked_at': timezone.localtime(timezone.now()),
    }


def _balance():
    row = MessagingGateway.objects.filter(centre__isnull=True, channel='SMS', is_enabled=True).first()
    if row is None:
        return '', 'SMS is not enabled on the organisation account.'
    try:
        return check_balance(open_gateway(row)), ''
    except ProviderError as exc:
        return row.last_balance, str(exc)
