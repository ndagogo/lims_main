"""Encrypt provider secrets before they are stored. The database never holds the raw key or password."""
import base64
import hashlib

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def _fernet():
    try:
        from cryptography.fernet import Fernet
    except ImportError as exc:
        raise ImproperlyConfigured(
            'The cryptography package is required before messaging credentials can be saved.'
        ) from exc
    material = (getattr(settings, 'MESSAGING_FERNET_KEY', '') or settings.SECRET_KEY).encode('utf-8')
    digest = hashlib.sha256(material).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def encrypt_secret(value):
    value = (value or '').strip()
    if not value:
        return ''
    return _fernet().encrypt(value.encode('utf-8')).decode('ascii')


def decrypt_secret(cipher):
    cipher = (cipher or '').strip()
    if not cipher:
        return ''
    return _fernet().decrypt(cipher.encode('ascii')).decode('utf-8')
