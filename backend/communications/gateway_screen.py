"""Platform screen for SMS, email, and WhatsApp accounts."""
import re

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import reverse

from core.audit import record_audit
from core.models import Centre

from .crypto import encrypt_secret
from .delivery import MULTITEXTER_BALANCE_KEY, MULTITEXTER_SMS_KEY, ProviderError, check_balance, open_gateway
from .models import MessagingGateway, NotificationOutbox
from .services import dispatch_one

SENDER_NAME = re.compile(r'^[A-Za-z0-9 ]{1,11}$')
MAIL_HOST = re.compile(r'^[A-Za-z0-9.\-]{1,253}$')

CHANNEL_FIELDS = {
    'SMS': {
        'provider': 'multitexter',
        'providers': [('multitexter', 'Multitexter SMS'), ('http', 'Custom HTTPS endpoint')],
        'auth_modes': MessagingGateway.AUTH_MODES,
        'help': 'Multitexter sends SMS. Leave the endpoints blank to use the official URLs. The sender name must be 11 characters or fewer and approved on the Multitexter account.',
        'default_endpoint': MULTITEXTER_SMS_KEY,
        'default_balance': MULTITEXTER_BALANCE_KEY,
    },
    'EMAIL': {
        'provider': 'smtp',
        'providers': [('smtp', 'Email (SMTP)')],
        'auth_modes': [],
        'help': 'Multitexter does not send email. Put the SMTP host, port, username, and password from the mailbox you use for patients.',
        'default_endpoint': '',
        'default_balance': '',
    },
    'WHATSAPP': {
        'provider': 'whatsapp_cloud',
        'providers': [('whatsapp_cloud', 'WhatsApp Cloud API'), ('http', 'Custom HTTPS endpoint')],
        'auth_modes': [],
        'help': 'Multitexter’s published API does not include WhatsApp. Paste a WhatsApp Cloud API URL such as https://graph.facebook.com/v21.0/PHONE_NUMBER_ID/messages and the access token.',
        'default_endpoint': '',
        'default_balance': '',
    },
}


def build_messaging_context(request):
    centre = _selected_centre(request.GET.get('centre'))
    rows = {
        row.channel: row
        for row in MessagingGateway.objects.filter(centre=centre)
    }
    organisation_rows = {
        row.channel: row
        for row in MessagingGateway.objects.filter(centre__isnull=True)
    } if centre is not None else {}
    cards = []
    for channel, label in NotificationOutbox.CHANNELS:
        spec = CHANNEL_FIELDS[channel]
        row = rows.get(channel)
        organisation = organisation_rows.get(channel)
        uses_organisation_secret = bool(centre and row and row.use_organisation_account and organisation and organisation.api_key_cipher)
        uses_org = bool(centre and row and row.use_organisation_account)
        secret_row = organisation if uses_org and organisation else row
        cards.append({
            'channel': channel,
            'label': label,
            'help': spec['help'],
            'providers': spec['providers'],
            'auth_modes': spec['auth_modes'],
            'provider': row.provider if row else spec['provider'],
            'is_enabled': row.is_enabled if row else False,
            'use_organisation_account': row.use_organisation_account if row else bool(centre),
            'auth_mode': (secret_row.auth_mode if uses_org and secret_row else None) or (row.auth_mode if row else 'api_key'),
            'username': (secret_row.username if uses_org and secret_row and secret_row.username else '') or (row.username if row else ''),
            'has_password': bool(secret_row and secret_row.password_cipher) if uses_org else bool(row and row.password_cipher),
            'has_api_key': bool(secret_row and secret_row.api_key_cipher) if uses_org else bool(row and row.api_key_cipher),
            'organisation_account_missing': bool(uses_org and not (organisation and (organisation.api_key_cipher or organisation.password_cipher))),
            'uses_organisation_secret': uses_organisation_secret,
            'send_endpoint': row.send_endpoint if row else '',
            'balance_endpoint': row.balance_endpoint if row else '',
            'sender_name': row.sender_name if row else '',
            'from_address': row.from_address if row else '',
            'smtp_port': row.smtp_port if row else 587,
            'use_tls': row.use_tls if row else True,
            'force_dnd': row.force_dnd if row else True,
            'default_endpoint': spec['default_endpoint'],
            'default_balance': spec['default_balance'],
            'last_balance': row.last_balance if row else '',
            'last_status': row.last_status if row else '',
            'last_checked_at': row.last_checked_at if row else None,
        })
    return {
        'cards': cards,
        'centres': Centre.objects.order_by('code'),
        'selected_centre': centre,
        'organisation_scope': centre is None,
    }


def handle_messaging_post(request):
    centre = _selected_centre(request.POST.get('centre'))
    action = request.POST.get('action') or 'save'
    try:
        saved = _save_all(request, centre)
    except ValidationError as exc:
        messages.error(request, ' '.join(exc.messages))
        return _redirect(centre)
    messages.success(request, 'Messaging settings saved.')
    if action == 'balance':
        _balance(request, saved.get(request.POST.get('balance_channel')))
    elif action == 'test':
        _test(request, centre, saved.get(request.POST.get('test_channel')))
    return _redirect(centre)


def _save_all(request, centre):
    saved = {}
    for channel, _label in NotificationOutbox.CHANNELS:
        saved[channel] = _save_channel(request, centre, channel)
    record_audit(
        request=request,
        actor=request.user,
        action='MESSAGING_GATEWAY_SAVED',
        object_type='MessagingGateway',
        object_id=str(centre.pk) if centre else 'organisation',
        centre=centre,
        detail={'channels': sorted(saved), 'scope': centre.code if centre else 'organisation'},
    )
    return saved


def _save_channel(request, centre, channel):
    prefix = channel.lower()
    spec = CHANNEL_FIELDS[channel]
    row = MessagingGateway.objects.filter(centre=centre, channel=channel).first()
    if row is None:
        row = MessagingGateway(centre=centre, channel=channel, provider=spec['provider'])
    provider = _text(request, f'{prefix}_provider') or spec['provider']
    if provider not in dict(spec['providers']):
        raise ValidationError(f'{channel} provider is not supported.')
    enabled = _checked(request, f'{prefix}_enabled')
    use_org = bool(centre) and _checked(request, f'{prefix}_use_organisation')
    sender = _text(request, f'{prefix}_sender_name')[:11]
    if sender and not SENDER_NAME.match(sender):
        raise ValidationError(f'{channel} sender name must be 11 letters, numbers, or spaces.')
    endpoint = _text(request, f'{prefix}_send_endpoint')
    balance = _text(request, f'{prefix}_balance_endpoint')
    if channel == 'EMAIL':
        endpoint = _mail_host(endpoint)
        provider = 'smtp'
    else:
        _https(endpoint, f'{channel} endpoint')
        _https(balance, f'{channel} balance endpoint')
    port = _port(request, f'{prefix}_smtp_port')
    if enabled and not use_org:
        _require_ready(request, row, channel, provider, endpoint, sender)
    row.provider = provider
    row.is_enabled = enabled
    row.use_organisation_account = use_org
    row.auth_mode = _text(request, f'{prefix}_auth_mode') or 'api_key'
    if row.auth_mode not in dict(MessagingGateway.AUTH_MODES):
        row.auth_mode = 'api_key'
    row.username = _text(request, f'{prefix}_username')[:255]
    row.send_endpoint = endpoint[:300]
    row.balance_endpoint = balance[:300]
    row.sender_name = sender
    row.from_address = _text(request, f'{prefix}_from_address')[:254]
    row.smtp_port = port
    row.use_tls = _checked(request, f'{prefix}_use_tls') or channel != 'EMAIL'
    if channel == 'EMAIL' and f'{prefix}_use_tls' in request.POST:
        row.use_tls = _checked(request, f'{prefix}_use_tls')
    row.force_dnd = _checked(request, f'{prefix}_force_dnd') if channel == 'SMS' else row.force_dnd
    password = request.POST.get(f'{prefix}_password') or ''
    api_key = request.POST.get(f'{prefix}_api_key') or ''
    if password.strip():
        row.password_cipher = encrypt_secret(password)
    if api_key.strip():
        row.api_key_cipher = encrypt_secret(api_key)
    row.save()
    _adopt_organisation_account(row)
    return row


def _adopt_organisation_account(row):
    """A centre that enters the shared wallet while the organisation account is empty saves that wallet."""
    if not row.centre_id or not row.use_organisation_account:
        return
    if not (row.api_key_cipher or row.password_cipher):
        return
    organisation = MessagingGateway.objects.filter(centre__isnull=True, channel=row.channel).first()
    if organisation is not None and (organisation.api_key_cipher or organisation.password_cipher):
        return
    if organisation is None:
        organisation = MessagingGateway(centre=None, channel=row.channel, provider=row.provider)
    organisation.provider = row.provider
    organisation.auth_mode = row.auth_mode
    organisation.username = row.username
    organisation.password_cipher = row.password_cipher
    organisation.api_key_cipher = row.api_key_cipher
    organisation.send_endpoint = row.send_endpoint
    organisation.balance_endpoint = row.balance_endpoint
    organisation.is_enabled = True
    organisation.use_organisation_account = False
    organisation.force_dnd = row.force_dnd
    if not organisation.sender_name:
        organisation.sender_name = row.sender_name
    organisation.save()


def _require_ready(request, row, channel, provider, endpoint, sender):
    prefix = channel.lower()
    if channel == 'SMS' and provider == 'multitexter':
        if not sender:
            raise ValidationError('SMS needs a sender name of up to 11 characters.')
        mode = _text(request, f'{prefix}_auth_mode') or 'api_key'
        if mode == 'api_key' and not (request.POST.get(f'{prefix}_api_key') or '').strip() and not row.api_key_cipher:
            raise ValidationError('SMS needs an API key, or switch to email and password.')
        if mode == 'password' and not _text(request, f'{prefix}_username'):
            raise ValidationError('SMS needs the Multitexter account email.')
        if mode == 'password' and not (request.POST.get(f'{prefix}_password') or '').strip() and not row.password_cipher:
            raise ValidationError('SMS needs the Multitexter password.')
    if channel == 'SMS' and provider == 'http' and not endpoint:
        raise ValidationError('The custom SMS endpoint is required.')
    if channel == 'EMAIL':
        if not endpoint:
            raise ValidationError('Email needs an SMTP host.')
        if not _text(request, f'{prefix}_from_address'):
            raise ValidationError('Email needs a From address.')
    if channel == 'WHATSAPP' and not endpoint:
        raise ValidationError('WhatsApp needs an endpoint.')
    if channel == 'WHATSAPP' and provider == 'whatsapp_cloud':
        if not (request.POST.get(f'{prefix}_api_key') or '').strip() and not row.api_key_cipher:
            raise ValidationError('WhatsApp needs an access token.')


def _balance(request, row):
    if row is None:
        messages.error(request, 'Save the account before checking the balance.')
        return
    try:
        amount = check_balance(open_gateway(row))
    except ProviderError as exc:
        messages.error(request, str(exc))
        return
    messages.success(request, f'SMS balance: {amount or "received"}.')


def _test(request, centre, row):
    if row is None or not row.is_enabled:
        messages.error(request, 'Enable and save the channel before sending a test.')
        return
    recipient = (request.POST.get('test_recipient') or '').strip()
    if not recipient:
        messages.error(request, 'Enter a phone number or email for the test.')
        return
    if centre is not None:
        target = centre
    else:
        overridden = MessagingGateway.objects.filter(
            channel=row.channel, is_enabled=True, centre__isnull=False,
        ).values_list('centre_id', flat=True)
        target = Centre.objects.exclude(pk__in=list(overridden)).order_by('code').first()
        if target is None:
            target = Centre.objects.order_by('code').first()
    if target is None:
        messages.error(request, 'Create a centre before sending a test message.')
        return
    note = NotificationOutbox.objects.create(
        centre=target,
        channel=row.channel,
        recipient=recipient[:255],
        subject='Messaging test',
        body='This is a messaging test from the platform. It does not include patient information.',
        created_by=request.user,
        status='QUEUED',
    )
    note = dispatch_one(note)
    if note.status == 'SENT':
        messages.success(request, f'Test {row.channel} accepted. Reference {note.provider_message_id or note.pk}.')
    else:
        messages.error(request, note.last_error or 'The test was not accepted.')


def _selected_centre(raw):
    raw = (raw or '').strip()
    if not raw:
        return None
    return Centre.objects.filter(pk=raw).first()


def _redirect(centre):
    url = reverse('platform-messaging')
    if centre is not None:
        return redirect(f'{url}?centre={centre.pk}')
    return redirect(url)


def _text(request, name):
    return (request.POST.get(name) or '').strip()


def _checked(request, name):
    return request.POST.get(name) in ('on', 'true', '1', 'yes')


def _https(value, label):
    if value and not value.lower().startswith('https://'):
        raise ValidationError(f'{label} must start with https://.')


def _mail_host(value):
    value = re.sub(r'^https?://', '', value.strip()).strip('/')
    if value and not MAIL_HOST.match(value):
        raise ValidationError('SMTP host can contain only letters, numbers, dots, and hyphens.')
    return value


def _port(request, name):
    raw = _text(request, name) or '587'
    if not raw.isdigit() or not 1 <= int(raw) <= 65535:
        raise ValidationError('SMTP port must be between 1 and 65535.')
    return int(raw)
