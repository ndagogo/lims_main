import uuid
from django.conf import settings
from django.db import models
from core.models import TimeStampedModel, Centre
from patients.models import Visit

class NotificationOutbox(TimeStampedModel):
    CHANNELS=[('SMS','SMS'),('EMAIL','Email'),('WHATSAPP','WhatsApp')]
    STATUSES=[('QUEUED','Queued'),('SENDING','Sending'),('SENT','Sent'),('FAILED','Failed'),('CANCELLED','Cancelled')]
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    centre=models.ForeignKey(Centre,on_delete=models.PROTECT,related_name='notifications')
    visit=models.ForeignKey(Visit,null=True,blank=True,on_delete=models.PROTECT,related_name='notifications')
    channel=models.CharField(max_length=10,choices=CHANNELS)
    recipient=models.CharField(max_length=255)
    subject=models.CharField(max_length=200,blank=True)
    body=models.TextField()
    status=models.CharField(max_length=12,choices=STATUSES,default='QUEUED',db_index=True)
    provider_message_id=models.CharField(max_length=200,blank=True)
    provider_reference=models.CharField(max_length=80,blank=True)
    sender_name=models.CharField(max_length=11,blank=True)
    delivery_status=models.CharField(max_length=40,blank=True)
    delivery_checked_at=models.DateTimeField(null=True,blank=True)
    attempts=models.PositiveSmallIntegerField(default=0)
    last_error=models.TextField(blank=True)
    scheduled_for=models.DateTimeField(null=True,blank=True)
    sent_at=models.DateTimeField(null=True,blank=True)
    idempotency_key=models.CharField(max_length=120, blank=True, default='', db_index=True)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL)
    class Meta: ordering=['-created_at']
    def __str__(self): return f'{self.channel} to {self.recipient} ({self.status})'

    @property
    def actual_status(self):
        """Handset or provider status. Accepted is not the same as delivered."""
        provider = (self.delivery_status or '').strip()
        if provider:
            return provider
        if (self.provider_message_id or '').startswith('log:'):
            return 'Logged only'
        if self.status == 'SENT' and self.channel == 'SMS':
            return 'Submitted'
        if self.status == 'SENT':
            return 'Accepted'
        return self.get_status_display()

class AppNotification(TimeStampedModel):
    """A notice shown inside the app. One row belongs to one person."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.CASCADE, related_name='in_app_notices',
    )
    patient = models.ForeignKey(
        'patients.Patient', null=True, blank=True, on_delete=models.CASCADE, related_name='in_app_notices',
    )
    doctor = models.ForeignKey(
        'referrals.ReferralDoctor', null=True, blank=True, on_delete=models.CASCADE, related_name='in_app_notices',
    )
    organisation = models.ForeignKey(
        'patients.OrganisationClient', null=True, blank=True, on_delete=models.CASCADE, related_name='in_app_notices',
    )
    centre = models.ForeignKey(Centre, null=True, blank=True, on_delete=models.SET_NULL, related_name='in_app_notices')
    title = models.CharField(max_length=160)
    body = models.CharField(max_length=400, blank=True)
    url = models.CharField(max_length=300, blank=True)
    event_key = models.CharField(max_length=80, blank=True, db_index=True)
    idempotency_key = models.CharField(max_length=160, null=True, blank=True, unique=True)
    read_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['user', 'created_at']),
            models.Index(fields=['patient', 'created_at']),
            models.Index(fields=['doctor', 'created_at']),
            models.Index(fields=['organisation', 'created_at']),
        ]

    def __str__(self):
        return self.title


class MessagingGateway(TimeStampedModel):
    """Admin-edited SMS, email, or WhatsApp account. A blank centre is the organisation default."""

    PROVIDERS = [
        ('multitexter', 'Multitexter SMS'),
        ('smtp', 'Email (SMTP)'),
        ('whatsapp_cloud', 'WhatsApp Cloud API'),
        ('http', 'Custom HTTPS endpoint'),
    ]
    AUTH_MODES = [('api_key', 'API key'), ('password', 'Username and password')]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    centre = models.ForeignKey(
        Centre, null=True, blank=True, on_delete=models.CASCADE, related_name='messaging_gateways',
    )
    channel = models.CharField(max_length=10, choices=NotificationOutbox.CHANNELS)
    provider = models.CharField(max_length=20, choices=PROVIDERS, default='multitexter')
    is_enabled = models.BooleanField(default=False)
    use_organisation_account = models.BooleanField(
        default=False,
        help_text='Centre row only. Send with the organisation credentials and this centre’s sender details.',
    )
    auth_mode = models.CharField(max_length=12, choices=AUTH_MODES, default='api_key')
    username = models.CharField(max_length=255, blank=True)
    password_cipher = models.TextField(blank=True)
    api_key_cipher = models.TextField(blank=True)
    send_endpoint = models.CharField(max_length=300, blank=True)
    balance_endpoint = models.CharField(max_length=300, blank=True)
    sender_name = models.CharField(max_length=11, blank=True)
    from_address = models.EmailField(blank=True)
    smtp_port = models.PositiveIntegerField(default=587)
    use_tls = models.BooleanField(default=True)
    force_dnd = models.BooleanField(
        default=True,
        help_text='Ask Multitexter to deliver SMS to numbers on Do Not Disturb. The sender name must be approved for this.',
    )
    last_balance = models.CharField(max_length=40, blank=True)
    last_status = models.CharField(max_length=240, blank=True)
    last_checked_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['channel'],
                condition=models.Q(centre__isnull=True),
                name='one_organisation_gateway_per_channel',
            ),
            models.UniqueConstraint(
                fields=['centre', 'channel'],
                condition=models.Q(centre__isnull=False),
                name='one_centre_gateway_per_channel',
            ),
        ]

    def __str__(self):
        scope = self.centre.code if self.centre_id else 'Organisation'
        return f'{scope} {self.channel}'


class NotificationTemplate(TimeStampedModel):
    key=models.SlugField(max_length=80,unique=True)
    name=models.CharField(max_length=120)
    channel=models.CharField(max_length=10,choices=NotificationOutbox.CHANNELS)
    subject_template=models.CharField(max_length=200,blank=True)
    body_template=models.TextField()
    is_active=models.BooleanField(default=True)
    def __str__(self): return self.name
