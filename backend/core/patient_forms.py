"""Whether a centre still requires a scanned patient registration or referral form."""

PATIENT_FORM_TYPES = ('REGISTRATION', 'REFERRAL')


def centre_requires_patient_form(centre) -> bool:
    """Enabled by default. A centre without a scanner can turn this off."""
    if centre is None:
        return True
    return bool(getattr(centre, 'require_patient_form', True))


def visit_patient_form_ok(visit, document_type=None) -> bool:
    """True when the form gate is satisfied for this visit.

    A specific document type outside the patient form (for example OTHER) is
    still checked even when the centre has turned the patient-form requirement off.
    """
    if document_type in (None, *PATIENT_FORM_TYPES) and not centre_requires_patient_form(getattr(visit, 'centre', None)):
        return True
    documents = visit.documents
    if document_type:
        return documents.filter(document_type=document_type).exists()
    return documents.filter(document_type__in=PATIENT_FORM_TYPES).exists()
