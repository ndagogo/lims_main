import uuid
from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.db.models import Q

class User(AbstractUser):
    """Platform user. Django Groups/Permissions provide role-based access."""
    TITLE_CHOICES = [
        ('', '—'), ('Mr', 'Mr'), ('Mrs', 'Mrs'), ('Miss', 'Miss'), ('Ms', 'Ms'),
        ('Dr', 'Dr'), ('Prof', 'Prof'),
    ]
    SEX_CHOICES = [
        ('', 'Not specified'), ('Female', 'Female'), ('Male', 'Male'), ('Other', 'Other'),
    ]
    MARITAL_CHOICES = [
        ('', 'Not specified'),
        ('SINGLE', 'Single'),
        ('MARRIED', 'Married'),
        ('DIVORCED', 'Divorced'),
        ('WIDOWED', 'Widowed'),
        ('SEPARATED', 'Separated'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField(unique=True)
    display_name = models.CharField(max_length=180, blank=True)
    title = models.CharField(max_length=20, blank=True, default='', choices=TITLE_CHOICES)
    other_names = models.CharField(max_length=120, blank=True)
    date_of_birth = models.DateField(null=True, blank=True)
    sex = models.CharField(max_length=20, blank=True, choices=SEX_CHOICES)
    marital_status = models.CharField(max_length=20, blank=True, choices=MARITAL_CHOICES)
    address = models.CharField(max_length=255, blank=True)
    must_change_password = models.BooleanField(default=False)
    failed_login_count = models.PositiveSmallIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    last_password_change = models.DateTimeField(null=True, blank=True)
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret = models.CharField(max_length=64, blank=True, default='')
    avatar = models.ImageField(
        upload_to='avatars/%Y/%m/', blank=True, null=True,
        help_text='Staff profile photograph.',
    )
    job_title = models.CharField(
        max_length=120, blank=True,
        help_text='Professional designation, e.g. Consultant Radiologist.',
    )
    staff_id = models.CharField(max_length=40, blank=True, help_text='Employee / staff number.')
    department = models.CharField(max_length=120, blank=True)
    specialty = models.CharField(max_length=120, blank=True)
    qualifications = models.CharField(
        max_length=255, blank=True,
        help_text='Credentials shown on reports, e.g. MBBS, FWACS.',
    )
    license_number = models.CharField(
        max_length=80, blank=True,
        help_text='Regulatory registration number (e.g. MDCN).',
    )
    license_authority = models.CharField(max_length=120, blank=True)
    phone_work = models.CharField(max_length=30, blank=True)
    phone_mobile = models.CharField(max_length=30, blank=True)
    notify_sms = models.BooleanField(default=True, help_text='Staff consents to SMS notifications.')
    notify_email = models.BooleanField(default=False, help_text='Staff consents to email notifications.')
    notify_whatsapp = models.BooleanField(default=False, help_text='Staff consents to WhatsApp notifications.')
    office_extension = models.CharField(max_length=20, blank=True)
    bio = models.TextField(blank=True, help_text='Short professional profile.')
    signature = models.ImageField(
        upload_to='signatures/%Y/%m/', blank=True, null=True,
        help_text='Handwritten or scanned signature shown on authenticated reports.',
    )
    signature_title = models.CharField(
        max_length=120, blank=True,
        help_text='Legacy title under signature; prefer job_title. Kept in sync from profile.',
    )

    def __str__(self):
        return self.display_name or self.get_full_name() or self.username

    @property
    def professional_title(self):
        return (self.job_title or self.signature_title or '').strip()

class TimeStampedModel(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        abstract = True

class Centre(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=8, unique=True)
    name = models.CharField(max_length=120)
    address = models.TextField(blank=True)
    phone = models.CharField(max_length=30, blank=True, help_text='Legacy primary phone; prefer CentrePhone rows.')
    email = models.EmailField(blank=True)
    logo = models.ImageField(upload_to='centre-logos/%Y/%m/', blank=True, null=True)
    timezone = models.CharField(max_length=64, default='Africa/Lagos')
    receipt_footer = models.TextField(
        blank=True,
        default='',
        help_text='Notes printed at the bottom of payment receipts for this centre.',
    )
    show_centre_name_on_receipt = models.BooleanField(
        default=True,
        help_text='When off, the centre display name is omitted from payment receipts.',
    )
    allow_same_user_result_lifecycle = models.BooleanField(
        default=False,
        help_text=(
            'When enabled, one staff member who holds entry + review + authenticate + release '
            'privileges may complete the full laboratory result path. Keep off for larger centres '
            'that require separation of duties.'
        ),
    )
    require_patient_form = models.BooleanField(
        default=True,
        help_text=(
            'When enabled, a scanned registration or referral form must be on the visit before '
            'result release, dispatch, and referring-doctor remap. Turn off for a centre with no scanner.'
        ),
    )
    allow_same_user_radiology_approval = models.BooleanField(
        default=False,
        help_text=(
            'YES: the radiologist who reported a result at this centre may also approve it. '
            'NO: a different radiologist must approve it.'
        ),
    )
    allow_part_paid_processing = models.BooleanField(
        default=False,
        help_text=(
            'When on, phlebotomy, radiology, and the laboratory can start work on a part-paid bill '
            'registered at this centre. Result release and dispatch still require full payment. '
            'Leave off to keep those benches closed until the bill is paid in full.'
        ),
    )
    allow_histopathology = models.BooleanField(
        default=True,
        help_text='When on, staff at this centre can open the histopathology desk.',
    )
    allow_cytopathology = models.BooleanField(
        default=True,
        help_text='When on, staff at this centre can open the cytopathology desk.',
    )
    allow_microbiology = models.BooleanField(
        default=True,
        help_text='When on, staff at this centre can open the microbiology desk.',
    )
    is_active = models.BooleanField(default=True)
    class Meta:
        ordering = ['name']
        permissions = [
            ('manage_centre_users', 'Can manage centre user access'),
            ('access_platform_controls', 'Can access sensitive platform configuration controls'),
            ('set_result_water_mark', 'Can set the result watermark text'),
        ]
    def __str__(self): return f'{self.code} — {self.name}'

    def receipt_phone_numbers(self):
        """Phone numbers ticked for payment receipts (falls back to legacy Centre.phone)."""
        rows = list(
            self.phone_numbers.filter(is_active=True, show_on_receipt=True).order_by('sort_order', 'created_at')
        )
        if rows:
            return [row.label_display() for row in rows]
        if self.phone:
            return [self.phone]
        return []

    def receipt_contact_line(self):
        phones = self.receipt_phone_numbers()
        parts = []
        if phones:
            parts.append(' · '.join(phones))
        if self.email:
            parts.append(self.email)
        return ' · '.join(parts)


class CentrePhone(TimeStampedModel):
    """One of several phone numbers for a centre; optionally shown on receipts."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    centre = models.ForeignKey(Centre, on_delete=models.CASCADE, related_name='phone_numbers')
    label = models.CharField(max_length=40, blank=True, default='', help_text='e.g. Front desk, Lab, WhatsApp')
    number = models.CharField(max_length=40)
    show_on_receipt = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'created_at']

    def __str__(self):
        return f'{self.centre.code} · {self.number}'

    def label_display(self):
        number = (self.number or '').strip()
        label = (self.label or '').strip()
        return f'{label}: {number}' if label else number


class CentreBank(TimeStampedModel):
    """Platform-admin bank accounts used when recording POS / Transfer payments."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    centre = models.ForeignKey(Centre, on_delete=models.CASCADE, related_name='bank_accounts')
    bank_name = models.CharField(max_length=120)
    account_name = models.CharField(max_length=180, blank=True, default='')
    account_number = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['bank_name', 'account_number']
        constraints = [
            models.UniqueConstraint(
                fields=['centre', 'bank_name', 'account_number'],
                name='uniq_centre_bank_account',
            ),
        ]

    def __str__(self):
        return f'{self.bank_name} · {self.account_number}'

    def display_label(self):
        name = (self.account_name or '').strip()
        if name:
            return f'{self.bank_name} — {name} ({self.account_number})'
        return f'{self.bank_name} ({self.account_number})'


class CentreReportFormat(TimeStampedModel):
    """Per-centre look-and-feel for laboratory and radiology result printouts."""
    LAYOUTS = [
        ('CLASSIC', 'Classic (centred letterhead)'),
        ('COMPACT', 'Compact (dense clinical)'),
        ('FORMAL', 'Formal (ruled sections)'),
        ('MODERN', 'Modern (accent bar)'),
    ]
    FONTS = [
        ('Helvetica', 'Helvetica (sans)'),
        ('Times-Roman', 'Times (serif)'),
        ('Courier', 'Courier (mono)'),
    ]
    HEADER_MODES = [
        ('LETTERHEAD', 'Centre letter heading'),
        ('COMPOSED', 'Logo, address, and phone'),
    ]
    ALIGNS = [('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')]
    centre = models.OneToOneField(Centre, on_delete=models.CASCADE, related_name='report_format')
    header_mode = models.CharField(max_length=12, choices=HEADER_MODES, default='COMPOSED')
    logo_align = models.CharField(max_length=8, choices=ALIGNS, default='LEFT')
    address_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    contact_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    title_lab = models.CharField(max_length=120, default='Laboratory Report')
    title_radiology = models.CharField(max_length=120, default='Radiology Report')
    header_text = models.TextField(blank=True, help_text='Optional line under the centre name.')
    footer_text = models.TextField(
        blank=True,
        default='Released copies are authorised for clinical use.',
    )
    show_logo = models.BooleanField(default=True)
    show_centre_address = models.BooleanField(default=True)
    show_centre_contact = models.BooleanField(default=True)
    primary_color = models.CharField(max_length=7, default='#102033')
    accent_color = models.CharField(max_length=7, default='#0f766e')
    layout_style = models.CharField(max_length=12, choices=LAYOUTS, default='CLASSIC')
    font_family = models.CharField(max_length=20, choices=FONTS, default='Helvetica')
    body_font_size = models.PositiveSmallIntegerField(default=10)
    margin_mm = models.PositiveSmallIntegerField(default=18)
    header_clearance_mm = models.PositiveSmallIntegerField(
        default=0,
        help_text='Space kept under the letter heading on page 1, in millimetres. 0 fits the heading automatically. Later pages are plain.',
    )
    footer_clearance_mm = models.PositiveSmallIntegerField(
        default=0,
        help_text='Space kept above the letter footer on page 1, in millimetres. 0 fits the footer automatically. Later pages are plain.',
    )
    show_authenticator_signature = models.BooleanField(default=True)
    signature_label = models.CharField(max_length=80, default='Authenticated by')
    header_file = models.FileField(
        upload_to='centre-letterhead/%Y/%m/', blank=True,
        help_text='Centre header artwork (PNG, JPG, or a one-page PDF) printed at the top of results.',
    )
    footer_file = models.FileField(
        upload_to='centre-letterhead/%Y/%m/', blank=True,
        help_text='Centre footer artwork (PNG, JPG, or a one-page PDF) printed at the bottom of results.',
    )
    watermark_text = models.CharField(
        max_length=80,
        blank=True,
        default='UNVERIFIED',
        help_text='Drawn on signed (FINAL) results until approval. Approved copies use APPROVED. Requires set_result_water_mark to change.',
    )

    def __str__(self):
        return f'Report format · {self.centre.code}'

    @property
    def header_is_pdf(self):
        return (self.header_file.name or '').lower().endswith('.pdf')

    @property
    def footer_is_pdf(self):
        return (self.footer_file.name or '').lower().endswith('.pdf')


class CentreReceiptFormat(TimeStampedModel):
    """Per-centre payment receipt layout for thermal and A4 printers."""
    PAPER_WIDTHS = [
        ('THERMAL_80', 'Thermal 80 mm (most common)'),
        ('THERMAL_58', 'Thermal 58 mm (compact)'),
        ('A4', 'A4 / letter sheet'),
    ]
    ALIGNS = [('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')]
    HEADER_ELEMENTS = ('logo', 'org_name', 'centre_name', 'address', 'contact')

    centre = models.OneToOneField(Centre, on_delete=models.CASCADE, related_name='receipt_format')
    paper_width = models.CharField(max_length=12, choices=PAPER_WIDTHS, default='THERMAL_80')
    show_org_name = models.BooleanField(default=True)
    show_logo = models.BooleanField(default=True)
    show_address = models.BooleanField(default=True)
    show_contact = models.BooleanField(default=True)
    show_footer = models.BooleanField(default=True)
    show_referral_doctor = models.BooleanField(
        default=False,
        help_text=(
            'When on, the referring doctor selected at patient registration is printed '
            'on payment receipts. Off by default. The centre placeholder for an unknown doctor is omitted.'
        ),
    )
    logo_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    org_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    name_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    address_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    contact_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    footer_align = models.CharField(max_length=8, choices=ALIGNS, default='CENTER')
    header_order = models.JSONField(
        default=list,
        blank=True,
        help_text='Ordered list of branding keys: logo, org_name, centre_name, address, contact.',
    )
    body_font_size = models.PositiveSmallIntegerField(default=11)
    margin_mm = models.PositiveSmallIntegerField(default=4)
    compact_mode = models.BooleanField(
        default=True,
        help_text='Tighter spacing suited to thermal rolls.',
    )

    def __str__(self):
        return f'Receipt format · {self.centre.code}'

    def normalized_header_order(self):
        allowed = set(self.HEADER_ELEMENTS)
        raw = self.header_order if isinstance(self.header_order, list) else []
        ordered = [key for key in raw if key in allowed]
        for key in self.HEADER_ELEMENTS:
            if key not in ordered:
                ordered.append(key)
        return ordered

    def paper_width_mm(self):
        if self.paper_width == 'THERMAL_58':
            return 58
        if self.paper_width == 'THERMAL_80':
            return 80
        return 210

    def is_thermal(self):
        return self.paper_width in ('THERMAL_58', 'THERMAL_80')


class UserCentreAccess(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='centre_access')
    centre = models.ForeignKey(Centre, on_delete=models.CASCADE, related_name='user_access')
    can_view = models.BooleanField(default=True)
    can_register = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_approve = models.BooleanField(default=False)
    is_default = models.BooleanField(default=False)
    granted_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='centre_access_grants')
    class Meta:
        constraints = [models.UniqueConstraint(fields=['user','centre'], name='unique_user_centre_access')]
        ordering = ['centre__name']
    def save(self, *args, **kwargs):
        # Keep one default centre per user.
        super().save(*args, **kwargs)
        if self.is_default:
            UserCentreAccess.objects.filter(user=self.user).exclude(pk=self.pk).update(is_default=False)
    def __str__(self): return f'{self.user} @ {self.centre}'

class SequenceCounter(models.Model):
    key = models.CharField(max_length=100, unique=True)
    value = models.PositiveBigIntegerField(default=0)

class AuditEvent(TimeStampedModel):
    """Enterprise audit trail. Timestamps are stored in UTC (USE_TZ); UI shows Africa/Lagos."""
    CATEGORIES = [
        ('AUTH', 'Authentication'),
        ('ACCESS', 'Access control'),
        ('CLINICAL', 'Clinical'),
        ('BILLING', 'Billing / finance'),
        ('ADMIN', 'Administration'),
        ('INTEGRATION', 'Integrations'),
        ('SYSTEM', 'System / HTTP'),
        ('OTHER', 'Other'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_events')
    action = models.CharField(max_length=80, db_index=True)
    category = models.CharField(max_length=20, choices=CATEGORIES, default='OTHER', db_index=True)
    object_type = models.CharField(max_length=100, db_index=True)
    object_id = models.CharField(max_length=100, blank=True, db_index=True)
    path = models.CharField(max_length=500, blank=True)
    method = models.CharField(max_length=10, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    browser = models.CharField(max_length=255, blank=True)
    location_hint = models.CharField(
        max_length=120, blank=True,
        help_text='Coarse network location from trusted proxy headers (country/region). Not GPS.',
    )
    centre = models.ForeignKey(Centre, null=True, blank=True, on_delete=models.SET_NULL)
    department = models.CharField(max_length=120, blank=True, db_index=True)
    patient_ref = models.CharField(max_length=80, blank=True, db_index=True, help_text='UHID or patient identifier')
    visit_ref = models.CharField(max_length=80, blank=True, db_index=True)
    order_ref = models.CharField(max_length=80, blank=True, db_index=True)
    result_ref = models.CharField(max_length=80, blank=True, db_index=True)
    previous_values = models.JSONField(default=dict, blank=True)
    new_values = models.JSONField(default=dict, blank=True)
    reason = models.TextField(blank=True)
    approval_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='audit_events_approved',
    )
    approval_note = models.TextField(blank=True)
    evidence_ref = models.CharField(max_length=255, blank=True, help_text='Reference to supporting evidence (doc id, file path, ticket).')
    evidence_note = models.TextField(blank=True)
    detail = models.JSONField(default=dict, blank=True)
    class Meta:
        ordering = ['-created_at']
        permissions = [('view_sensitive_audit_details', 'Can view sensitive audit details')]
        indexes = [
            models.Index(fields=['-created_at', 'action'], name='core_audite_created_1b2e8a_idx'),
            models.Index(fields=['actor', '-created_at'], name='core_audite_actor_i_7c4d2f_idx'),
            models.Index(fields=['centre', '-created_at'], name='core_audite_centre__9a1c4e_idx'),
        ]
    def __str__(self): return f'{self.created_at} {self.action} {self.object_type} {self.object_id}'


class ResultLedger(TimeStampedModel):
    """One row per result action. Repeat dispatches each get their own row."""

    SERVICES = [('RADIOLOGY', 'Radiology'), ('LABORATORY', 'Laboratory')]
    KINDS = [
        ('DISPATCH', 'Dispatch'),
        ('MODIFY', 'Return for modification'),
        ('APPROVE', 'Approve'),
    ]
    service = models.CharField(max_length=20, choices=SERVICES, db_index=True)
    kind = models.CharField(max_length=20, choices=KINDS, db_index=True)
    visit = models.ForeignKey('patients.Visit', on_delete=models.PROTECT, related_name='result_ledger')
    object_type = models.CharField(max_length=40)
    object_id = models.CharField(max_length=64, db_index=True)
    summary = models.CharField(max_length=200, blank=True)
    reason = models.TextField(blank=True)
    collector_id = models.FileField(
        upload_to='collector-ids/%Y/%m/', blank=True,
        help_text='Copy of the identification shown by a third party who collected the result.',
    )
    print_style = models.CharField(
        max_length=20, blank=True, default='',
        help_text='letterhead or plain. Plain omits the centre header and footer for pre-printed paper.',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='result_ledger_entries',
    )

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['service', 'kind', '-created_at'], name='core_result_svc_kind_idx'),
        ]

    def __str__(self):
        return f'{self.kind} {self.service} {self.object_id}'


class ResultVersionArchive(TimeStampedModel):
    """Frozen copy of a released result kept when Modified Approval returns it."""

    SERVICES = ResultLedger.SERVICES
    ledger = models.OneToOneField(
        ResultLedger, on_delete=models.CASCADE, related_name='version_archive',
    )
    service = models.CharField(max_length=20, choices=SERVICES, db_index=True)
    visit = models.ForeignKey('patients.Visit', on_delete=models.PROTECT, related_name='result_version_archives')
    object_type = models.CharField(max_length=40)
    object_id = models.CharField(max_length=64, db_index=True)
    version = models.PositiveIntegerField(default=1)
    snapshot = models.JSONField(default=dict, blank=True)
    pdf = models.FileField(
        upload_to='result-versions/%Y/%m/', blank=True,
        help_text='PDF copy of the result as it stood when it was returned for modification.',
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='result_version_archives',
    )

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['service', 'object_id', '-version'], name='core_result_ver_obj_idx'),
        ]

    def __str__(self):
        return f'{self.service} {self.object_id} v{self.version}'


class OrganizationProfile(TimeStampedModel):
    """Singleton client/business identity for the deployed tenant (centres stay separate)."""
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    legal_name = models.CharField(
        max_length=180,
        default='Health Focus Diagnostics Nigeria',
        help_text='Full business name shown on invoices, receipts, and reports.',
    )
    short_name = models.CharField(
        max_length=40,
        default='HFDN',
        help_text='Short brand used in navigation and page titles.',
    )
    document_prefix = models.CharField(
        max_length=12,
        default='HFDN',
        help_text='Prefix for invoice, receipt, and patient ID numbers (letters/numbers only).',
    )
    tagline = models.CharField(
        max_length=120,
        blank=True,
        default='LIS · RIS',
        help_text='Optional subtitle under the brand in the staff shell.',
    )
    ops_alert_email = models.EmailField(
        blank=True,
        default='',
        help_text='Optional vendor email for critical server errors. Railway ERROR_ALERT_EMAIL is preferred and always included when set.',
    )
    idle_timeout_minutes = models.PositiveIntegerField(
        default=10,
        help_text='Minutes of staff inactivity before automatic sign-out. Set 0 to disable.',
    )
    result_link_hours = models.PositiveIntegerField(
        default=2,
        help_text='How long a patient result link stays valid after a result is released or a radiology report is approved.',
    )

    class Meta:
        verbose_name = 'Organization profile'
        verbose_name_plural = 'Organization profile'

    def __str__(self):
        return self.legal_name or self.short_name or 'Organization'

    def clean(self):
        from django.core.exceptions import ValidationError
        import re
        self.legal_name = ' '.join((self.legal_name or '').split()).strip()[:180]
        self.short_name = ' '.join((self.short_name or '').split()).strip()[:40]
        self.ops_alert_email = (self.ops_alert_email or '').strip()
        prefix = re.sub(r'[^A-Za-z0-9]', '', (self.document_prefix or '').strip().upper())[:12]
        if not self.legal_name:
            raise ValidationError({'legal_name': 'Enter the client / business legal name.'})
        if not self.short_name:
            raise ValidationError({'short_name': 'Enter a short brand name.'})
        if not prefix:
            raise ValidationError({'document_prefix': 'Enter a document prefix (letters or numbers).'})
        self.document_prefix = prefix
        minutes = self.idle_timeout_minutes
        if minutes is None:
            minutes = 10
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            raise ValidationError({'idle_timeout_minutes': 'Enter a whole number of minutes.'})
        if minutes < 0 or minutes > 24 * 60:
            raise ValidationError({'idle_timeout_minutes': 'Use 0 to disable, or 1–1440 minutes.'})
        self.idle_timeout_minutes = minutes
        hours = self.result_link_hours
        if hours is None:
            hours = 2
        try:
            hours = int(hours)
        except (TypeError, ValueError):
            raise ValidationError({'result_link_hours': 'Enter a whole number of hours.'})
        if hours < 1 or hours > 24 * 30:
            raise ValidationError({'result_link_hours': 'Use 1–720 hours (30 days).'})
        self.result_link_hours = hours

    def save(self, *args, **kwargs):
        self.pk = 1
        self.full_clean()
        return super().save(*args, **kwargs)
