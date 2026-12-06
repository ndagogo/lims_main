"""Laboratory separation-of-duties helpers (with optional same-user lifecycle)."""
from rest_framework.exceptions import PermissionDenied, ValidationError


def centre_allows_same_user_lifecycle(centre):
    return bool(getattr(centre, 'allow_same_user_result_lifecycle', False))


def assert_not_same_person(*, user, other_user_id, message, centre=None, stage=''):
    """Block when the same person would act twice, unless the centre allows it."""
    if other_user_id is None or user is None:
        return
    if other_user_id != getattr(user, 'id', None):
        return
    if centre is not None and centre_allows_same_user_lifecycle(centre):
        return
    raise PermissionDenied(message)


def assert_authenticator_has_signature(user):
    """Authenticated reports must carry a signature image from the signer."""
    from core.report_format import signature_file_exists

    signature = getattr(user, 'signature', None)
    path = ''
    if signature:
        try:
            path = signature.name or ''
        except ValueError:
            path = ''
    if path and signature_file_exists(path):
        return
    raise ValidationError(
        'Upload your report signature under Account → Profile before authenticating results. '
        'Authenticated reports must show the authenticator’s signature.'
    )
