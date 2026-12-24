"""Send one outbox row through the gateway an administrator saved."""
import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.utils import timezone

from .crypto import decrypt_secret
from .models import MessagingGateway

MULTITEXTER_SMS_KEY = 'https://app.multitexter.com/v2/app/sendsms'
MULTITEXTER_SMS_PASSWORD = 'https://app.multitexter.com/v2/app/sms'
MULTITEXTER_BALANCE_KEY = 'https://app.multitexter.com/v2/app/balance'
MULTITEXTER_BALANCE_PASSWORD = 'https://app.multitexter.com/v2/app/getbalance'

STATUS_TEXT = {
    1: 'Message has been sent successfully',
    -2: 'Invalid parameter',
    -3: 'Account suspended',
    -4: 'Invalid sender name',
    -5: 'Invalid message content',
    -6: 'Invalid recipient',
    -7: 'Insufficient units',
    -10: 'Unknown provider error',
    401: 'Unauthenticated',
}


class ProviderError(Exception):
    """A short message that is safe to store. It never includes credentials."""


@dataclass
class ResolvedGateway:
    row: MessagingGateway
    provider: str
    auth_mode: str
    username: str
    password: str
    api_key: str
    send_endpoint: str
    balance_endpoint: str
    sender_name: str
    from_address: str
    smtp_port: int
    use_tls: bool
    force_dnd: bool


def active_gateway(centre, channel):
    centre_row = None
    if centre is not None:
        centre_row = MessagingGateway.objects.filter(centre=centre, channel=channel, is_enabled=True).first()
    platform_row = MessagingGateway.objects.filter(centre__isnull=True, channel=channel, is_enabled=True).first()
    if centre_row:
        return centre_row, platform_row
    if platform_row:
        return platform_row, None
    return None, None


def open_gateway(row):
    """Read one saved row, including a centre row that borrows the organisation credentials."""
    if row is None:
        return None
    platform_row = None
    if row.centre_id:
        platform_row = MessagingGateway.objects.filter(centre__isnull=True, channel=row.channel).first()
    if row.use_organisation_account:
        org_ready = platform_row is not None and (platform_row.api_key_cipher or platform_row.password_cipher)
        centre_ready = bool(row.api_key_cipher or row.password_cipher)
        if org_ready:
            source = platform_row
        elif centre_ready:
            # The centre page accepted credentials while "use the organisation account" was on,
            # and the organisation account itself was never saved.
            source = row
        else:
            raise ProviderError(
                f'{row.channel} is set to use the organisation account, and that account is not saved. '
                'Choose Organisation default, save the credentials, then try again.'
            )
    else:
        source = row
    sender = (row.sender_name or (platform_row.sender_name if platform_row else '') or '')[:11]
    from_address = row.from_address or (platform_row.from_address if platform_row else '')
    return ResolvedGateway(
        row=row,
        provider=source.provider,
        auth_mode=source.auth_mode,
        username=source.username,
        password=decrypt_secret(source.password_cipher),
        api_key=decrypt_secret(source.api_key_cipher),
        send_endpoint=(source.send_endpoint or '').strip(),
        balance_endpoint=(source.balance_endpoint or '').strip(),
        sender_name=sender,
        from_address=from_address,
        smtp_port=source.smtp_port or 587,
        use_tls=source.use_tls,
        force_dnd=row.force_dnd,
    )


def resolve(centre, channel):
    row, _platform = active_gateway(centre, channel)
    return open_gateway(row)


def deliver(note):
    """Return a provider id when a saved gateway handles this message. None means no gateway is enabled."""
    if active_gateway(note.centre, note.channel)[0] is None:
        return None
    resolved = resolve(note.centre, note.channel)
    if note.channel == 'SMS':
        return _send_sms(resolved, note)
    if note.channel == 'EMAIL':
        return _send_email(resolved, note)
    if note.channel == 'WHATSAPP':
        return _send_whatsapp(resolved, note)
    raise ProviderError('Unknown notification channel.')


def check_balance(resolved):
    if resolved.provider != 'multitexter':
        raise ProviderError('Balance check is available for the Multitexter SMS account.')
    if resolved.auth_mode == 'api_key':
        if not resolved.api_key:
            raise ProviderError('Save an API key before checking the balance.')
        url = resolved.balance_endpoint or MULTITEXTER_BALANCE_KEY
        payload, headers = {'format': True}, _bearer(resolved.api_key)
    else:
        if not resolved.username or not resolved.password:
            raise ProviderError('Save the Multitexter email and password before checking the balance.')
        url = resolved.balance_endpoint or MULTITEXTER_BALANCE_PASSWORD
        payload = {'email': resolved.username, 'password': resolved.password, 'format': True}
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    data = _post_json(url, payload, headers, resolved)
    amount = _balance_amount(data)
    resolved.row.last_balance = amount[:40]
    resolved.row.last_status = 'Balance checked'
    resolved.row.last_checked_at = timezone.now()
    resolved.row.save(update_fields=['last_balance', 'last_status', 'last_checked_at', 'updated_at'])
    return amount


def to_msisdn(raw):
    digits = re.sub(r'\D', '', raw or '')
    if digits.startswith('234') and len(digits) >= 13:
        return digits
    if digits.startswith('0') and len(digits) == 11:
        return '234' + digits[1:]
    if len(digits) == 10:
        return '234' + digits
    return digits


def _send_sms(resolved, note):
    recipient = to_msisdn(note.recipient)
    if len(recipient) < 10:
        raise ProviderError('The SMS recipient is not a usable phone number.')
    sender = (resolved.sender_name or 'HFDN')[:11]
    if resolved.provider == 'http':
        return _send_http(resolved, note, recipient)
    if resolved.provider != 'multitexter':
        raise ProviderError('This SMS gateway provider is not supported.')
    body = {
        'message': note.body,
        'sender_name': sender,
        'recipients': recipient,
        'forcednd': '1' if resolved.force_dnd else '0',
    }
    if resolved.auth_mode == 'api_key':
        if not resolved.api_key:
            raise ProviderError('The Multitexter API key is not saved.')
        url = resolved.send_endpoint or MULTITEXTER_SMS_KEY
        headers = _bearer(resolved.api_key)
    else:
        if not resolved.username or not resolved.password:
            raise ProviderError('The Multitexter email and password are not saved.')
        url = resolved.send_endpoint or MULTITEXTER_SMS_PASSWORD
        body['email'] = resolved.username
        body['password'] = resolved.password
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    data = _post_json(url, body, headers, resolved)
    code, text = _provider_status(data)
    if code != 1:
        raise ProviderError(text)
    _remember(resolved, data)
    note.sender_name = sender
    note.provider_reference = str(data.get('remotemsgid') or data.get('remote_msgid') or '')[:80]
    note.save(update_fields=['sender_name', 'provider_reference', 'updated_at'])
    return str(data.get('msgid') or data.get('Msgid') or '')[:200]


def _send_email(resolved, note):
    if resolved.provider != 'smtp':
        raise ProviderError('Email is sent through SMTP. Choose that provider and save the mail host.')
    host = resolved.send_endpoint
    if not host:
        raise ProviderError('The SMTP host is not saved.')
    sender = resolved.from_address or settings.DEFAULT_FROM_EMAIL
    if not sender:
        raise ProviderError('The From address is not saved.')
    connection = get_connection(
        backend='django.core.mail.backends.smtp.EmailBackend',
        host=host,
        port=resolved.smtp_port,
        username=resolved.username,
        password=resolved.password,
        use_tls=resolved.use_tls,
        timeout=getattr(settings, 'EMAIL_TIMEOUT', 10),
    )
    from core.organization import organization_short_name
    message = EmailMessage(
        subject=note.subject or f'{organization_short_name()} notification',
        body=note.body,
        from_email=sender,
        to=[note.recipient],
        connection=connection,
    )
    message.send(fail_silently=False)
    return f'email:{note.pk}'


def _send_whatsapp(resolved, note):
    recipient = to_msisdn(note.recipient)
    if len(recipient) < 10:
        raise ProviderError('The WhatsApp recipient is not a usable phone number.')
    if resolved.provider == 'http':
        return _send_http(resolved, note, recipient)
    if resolved.provider != 'whatsapp_cloud':
        raise ProviderError('Choose WhatsApp Cloud API or a custom HTTPS endpoint.')
    if not resolved.send_endpoint or not resolved.api_key:
        raise ProviderError('Save the WhatsApp endpoint and access token.')
    payload = {
        'messaging_product': 'whatsapp',
        'to': recipient,
        'type': 'text',
        'text': {'preview_url': False, 'body': note.body[:4096]},
    }
    data = _post_json(resolved.send_endpoint, payload, _bearer(resolved.api_key), resolved)
    messages = data.get('messages') if isinstance(data, dict) else None
    if isinstance(messages, list) and messages:
        return str(messages[0].get('id') or '')[:200]
    if isinstance(data, dict) and data.get('error'):
        detail = data['error'].get('message') if isinstance(data['error'], dict) else 'WhatsApp rejected the message.'
        raise ProviderError(_hide(str(detail), resolved)[:240])
    return ''


def _send_http(resolved, note, recipient):
    if not resolved.send_endpoint:
        raise ProviderError('The custom endpoint is not saved.')
    payload = {'id': str(note.pk), 'to': recipient, 'subject': note.subject, 'body': note.body}
    data = _post_json(resolved.send_endpoint, payload, _bearer(resolved.api_key), resolved)
    if isinstance(data, dict) and str(data.get('status', '1')) not in ('1', 'ok', 'OK', 'true', 'True'):
        raise ProviderError(_hide(str(data.get('msg') or 'The endpoint rejected the message.'), resolved)[:240])
    return str((data or {}).get('msgid') or (data or {}).get('id') or note.pk)[:200]


def _bearer(token):
    headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
    if token:
        headers['Authorization'] = f'Bearer {token}'
    return headers


def _post_json(url, payload, headers, resolved):
    if not str(url).lower().startswith('https://'):
        raise ProviderError('The provider endpoint must start with https://.')
    raw = json.dumps(payload).encode('utf-8')
    headers = dict(headers)
    headers.setdefault('User-Agent', 'HFDN-HealthPlatform/1.0')
    request = urllib.request.Request(url, data=raw, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            text = response.read().decode('utf-8', errors='replace')
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode('utf-8', errors='replace')[:240]
        raise ProviderError(f'The provider returned HTTP {exc.code}. {_hide(detail, resolved)}'.strip()) from exc
    except urllib.error.URLError as exc:
        raise ProviderError('The provider could not be reached.') from exc
    if not text.strip():
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProviderError('The provider returned a response that was not JSON.') from exc


def _provider_status(data):
    if not isinstance(data, dict):
        return None, 'The provider returned an unexpected response.'
    try:
        code = int(data.get('status'))
    except (TypeError, ValueError):
        code = None
    text = str(data.get('msg') or STATUS_TEXT.get(code) or 'The provider did not accept the message.')[:240]
    return code, text


def _balance_amount(data):
    if not isinstance(data, dict):
        return ''
    userbalance = data.get('userbalance') if isinstance(data.get('userbalance'), dict) else {}
    return str(data.get('amount') or userbalance.get('amount') or data.get('balance') or '')


def _remember(resolved, data):
    balance = _balance_amount(data)
    if balance:
        resolved.row.last_balance = balance[:40]
    resolved.row.last_status = 'Last message accepted'
    resolved.row.last_checked_at = timezone.now()
    resolved.row.save(update_fields=['last_balance', 'last_status', 'last_checked_at', 'updated_at'])


def _hide(text, resolved):
    cleaned = text or ''
    for secret in (resolved.password, resolved.api_key, resolved.username):
        if secret and secret in cleaned:
            cleaned = cleaned.replace(secret, '[hidden]')
    return cleaned
