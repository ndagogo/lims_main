import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils import timezone
from core.models import TimeStampedModel, Centre, SequenceCounter
from patients.models import Visit

class ServiceGroup(TimeStampedModel):
    """Named lab service group; its single-digit code is embedded in sample IDs and must be unique."""
    name = models.CharField(max_length=80)
    code = models.CharField(max_length=1, help_text='Single digit used in sample IDs. Must be unique.')
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name', 'code']
        constraints = [
            models.UniqueConstraint(fields=['name', 'code'], name='uniq_service_group_name_code'),
            models.UniqueConstraint(fields=['code'], name='uniq_service_group_code'),
        ]

    def __str__(self):
        return f'{self.code} — {self.name}'

    def clean(self):
        code = (self.code or '').strip()
        if not code or len(code) != 1 or not code.isdigit():
            raise ValidationError({'code': 'Service group code must be a single digit.'})
        taken = ServiceGroup.objects.filter(code=code)
        if self.pk:
            taken = taken.exclude(pk=self.pk)
        owner = taken.first()
        if owner is not None:
            raise ValidationError({
                'code': f'Digit {code} is already used by {owner.name}. Each service group code must be unique.',
            })
        qs = ServiceGroup.objects.filter(name__iexact=self.name)
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        if qs.exists():
            raise ValidationError({'name': 'Hey, Service group already exists.'})


class SpecimenType(TimeStampedModel):
    """Managed specimen list. Each test picks one; the name is copied onto the test for collection."""
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class ContainerType(TimeStampedModel):
    """Managed container list. A test may use more than one."""
    name = models.CharField(max_length=80, unique=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class StatType(TimeStampedModel):
    """Priority chosen for each ordered test at registration."""
    name = models.CharField(max_length=40, unique=True)
    color = models.CharField(max_length=7, default='#198754')
    text_color = models.CharField(max_length=7, default='#ffffff')
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_default = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'name']

    def __str__(self):
        return self.name


class Test(TimeStampedModel):
    code = models.CharField(max_length=30, unique=True, editable=False)
    name = models.CharField(max_length=160)
    department = models.CharField(max_length=80, default='PATHOLOGY')
    department_code = models.CharField(max_length=1, default='1')
    discipline = models.CharField(
        max_length=32, default='GENERAL',
        help_text='Desk this test belongs on. GENERAL stays on the existing chemistry worklists.',
    )
    service_group = models.ForeignKey(
        ServiceGroup, on_delete=models.PROTECT, related_name='tests',
    )
    # Denormalized from service_group for sample ID generation and legacy filters.
    service_group_code = models.CharField(max_length=1, default='1')
    specimen_type = models.ForeignKey(
        SpecimenType, null=True, blank=True, on_delete=models.PROTECT, related_name='tests',
    )
    container_types = models.ManyToManyField(ContainerType, blank=True, related_name='tests')
    specimen = models.CharField(max_length=80, blank=True, help_text='Copied from the selected specimen type.')
    collection_requirements = models.TextField(blank=True, help_text='Phlebotomy / collection requirements.')
    sample_volume = models.CharField(max_length=40, blank=True, help_text='Required sample volume, e.g. 3 mL.')
    container = models.CharField(max_length=80, blank=True, help_text='Copied from the selected container types.')
    handling_instructions = models.TextField(blank=True, help_text='Transport and handling instructions.')
    default_workflow_code = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Preferred workflow template code (e.g. NORMAL). Assignments still take precedence.',
    )
    tat_target_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Catalogue turnaround target in minutes. Dedicated TatRule may override.',
    )
    is_outsourceable = models.BooleanField(default=False)
    default_outsource = models.BooleanField(
        default=False,
        help_text='When true, new orders for this test default to outsourced pricing/path if configured.',
    )
    comments_required = models.BooleanField(
        default=False,
        help_text='Require a narrative/comment before result submission.',
    )
    default_template = models.ForeignKey(
        'ResultTemplate', null=True, blank=True, on_delete=models.SET_NULL,
        related_name='default_for_tests',
    )
    is_active = models.BooleanField(default=True)
    code_locked = models.BooleanField(
        default=True,
        help_text='When true the auto-assigned test code cannot be changed.',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(Lower('name'), name='uniq_test_name_ci'),
        ]

    def clean(self):
        from laboratory.test_names import DUPLICATE_TEST_NAME_MESSAGE, normalize_test_name, test_name_taken
        self.name = normalize_test_name(self.name)
        if not self.service_group_id:
            raise ValidationError({'service_group': 'Each test must be mapped to a service group.'})
        if self.default_template_id and self.default_template.test_id != self.pk:
            raise ValidationError({'default_template': 'Default template must belong to this test.'})
        if self.name and test_name_taken(self.name, exclude_pk=self.pk):
            raise ValidationError({'name': DUPLICATE_TEST_NAME_MESSAGE})

    def save(self, *args, **kwargs):
        from laboratory.test_names import assert_test_name_available, normalize_test_name
        if not self.service_group_id:
            raise ValidationError({'service_group': 'Each test must be mapped to a service group.'})
        self.name = normalize_test_name(self.name)
        assert_test_name_available(self.name, exclude_pk=self.pk)
        self.service_group_code = self.service_group.code
        if self.pk:
            previous = type(self).objects.filter(pk=self.pk).only('code', 'code_locked').first()
            if previous and previous.code_locked and previous.code and self.code != previous.code:
                raise ValidationError({'code': 'Test codes are immutable once assigned.'})
        if not self.code:
            from laboratory.test_codes import allocate_test_code
            self.code = allocate_test_code(self.name)
            self.code_locked = True
        super().save(*args, **kwargs)
        if self.default_template_id is None:
            from laboratory.formats import ensure_test_format
            ensure_test_format(self)

    def __str__(self): return f'{self.code} — {self.name}'


class TestInterpretation(TimeStampedModel):
    """Centre-specific interpretive comment printed on a laboratory result."""
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name='interpretations')
    centre = models.ForeignKey(Centre, on_delete=models.CASCADE, related_name='test_interpretations')
    body = models.TextField(blank=True, default='')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['test', 'centre'], name='uniq_test_interpretation_centre'),
        ]
        ordering = ['test__name', 'centre__name']

    def __str__(self):
        return f'{self.test.code} / {self.centre.code}'


class Tariff(TimeStampedModel):
    STATUS_CHOICES = [
        ('DRAFT', 'Not approved'),
        ('APPROVAL', 'Approved'),
        ('INACTIVE', 'Inactive'),
    ]
    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=40, unique=True, blank=True, default='')
    centre = models.ForeignKey(
        Centre, null=True, blank=True, on_delete=models.PROTECT, related_name='tariffs',
    )
    effective_from = models.DateField(null=True, blank=True)
    effective_to = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='DRAFT')
    version = models.PositiveIntegerField(default=1)
    is_outsource_enabled = models.BooleanField(default=False)
    copied_from = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='copies',
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='tariffs_created',
    )
    modified_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='tariffs_modified',
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='tariffs_approved',
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    is_active = models.BooleanField(default=True)
    deletion_requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='tariff_deletions_requested',
    )
    deletion_confirmed_username = models.CharField(max_length=150, blank=True, default='')
    deletion_agreement_accepted = models.BooleanField(default=False)

    class Meta:
        permissions = [
            ('upload_tariff', 'Can upload tariff data from CSV/Excel'),
            ('clone_tariff', 'Can clone an existing tariff'),
            ('approve_tariff', 'Can approve a tariff'),
            ('delete_tariff_confirmed', 'Can confirm dangerous tariff deletion'),
        ]

    def __str__(self):
        return f'{self.code or self.name}'

    def save(self, *args, **kwargs):
        if not self.code:
            from laboratory.tariff_codes import allocate_tariff_code
            self.code = allocate_tariff_code(centre=self.centre)
        if self.status == 'INACTIVE':
            self.is_active = False
        elif self.status == 'APPROVAL':
            self.is_active = True
        super().save(*args, **kwargs)

class TestPrice(TimeStampedModel):
    tariff = models.ForeignKey(Tariff, on_delete=models.PROTECT)
    test = models.ForeignKey(Test, on_delete=models.PROTECT)
    price = models.DecimalField(max_digits=12, decimal_places=2)
    outsource_price = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    percentage = models.DecimalField(
        max_digits=7, decimal_places=2, default=0,
        help_text='Discount or markup percentage applied when configuring this tariff line.',
    )
    class Meta: unique_together=[('tariff','test')]


class TariffActivity(TimeStampedModel):
    """Full history of tariff create / modify / clone / upload / delete actions."""
    ACTIONS = [
        ('CREATED', 'Created'),
        ('UPDATED', 'Updated'),
        ('CLONED', 'Cloned'),
        ('PRICES_SAVED', 'Prices saved'),
        ('UPLOADED', 'Uploaded'),
        ('APPROVED', 'Approved'),
        ('ACTIVATED', 'Activated'),
        ('DEACTIVATED', 'Deactivated'),
        ('DELETE_REQUESTED', 'Delete requested'),
        ('DELETED', 'Deleted'),
    ]
    tariff = models.ForeignKey(Tariff, null=True, blank=True, on_delete=models.SET_NULL, related_name='activities')
    tariff_code = models.CharField(max_length=40, blank=True, default='')
    tariff_name = models.CharField(max_length=100, blank=True, default='')
    action = models.CharField(max_length=30, choices=ACTIONS)
    detail = models.JSONField(default=dict, blank=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

    class Meta:
        ordering = ['-created_at']

class LabOrder(TimeStampedModel):
    STATUS_CHOICES=[('ORDERED','Ordered'),('COLLECTION_PENDING','Collection pending'),('IN_PROGRESS','In progress'),('COMPLETED','Completed'),('CANCELLED','Cancelled')]
    id=models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    visit=models.ForeignKey(Visit,on_delete=models.PROTECT,related_name='lab_orders')
    test=models.ForeignKey(Test,on_delete=models.PROTECT)
    tariff=models.ForeignKey(Tariff,null=True,on_delete=models.PROTECT)
    price=models.DecimalField(max_digits=12,decimal_places=2,default=0)
    status=models.CharField(max_length=24,choices=STATUS_CHOICES,default='ORDERED')
    stat=models.ForeignKey(StatType, null=True, blank=True, on_delete=models.PROTECT, related_name='lab_orders')
    def __str__(self): return f'{self.visit.visit_id} / {self.test.code}'

class SampleCodeConfig(TimeStampedModel):
    centre=models.OneToOneField(Centre,on_delete=models.PROTECT,related_name='sample_code_config')
    numeric_code=models.CharField(max_length=1, unique=True, help_text='One digit assigned to this centre, e.g. 2 for NOWAS')
    is_active=models.BooleanField(default=True)
    def __str__(self): return f'{self.centre.code}: {self.numeric_code}'

class Sample(TimeStampedModel):
    STATUS_CHOICES=[
        ('PENDING_COLLECTION','Pending collection'),('COLLECTED','Collected'),('BATCHED','Batched'),
        ('RECEIVED','Department received'),('PROCESSING','Processing'),('RESULT_ENTERED','Result entered'),
        ('UNDER_REVIEW','Under review'),('AUTHENTICATED','Authenticated'),('RELEASED','Released'),
        ('REJECTED','Rejected'),('SUPERSEDED','Superseded by recollection'),('CANCELLED','Cancelled'),
    ]
    DISPOSITIONS=[
        ('', '—'),
        ('REJECTED', 'Rejected'),
        ('UNSUITABLE', 'Unsuitable'),
        ('SUPERSEDED', 'Superseded'),
    ]
    TERMINAL_STATUSES = frozenset({'RELEASED', 'CANCELLED', 'REJECTED', 'SUPERSEDED'})
    sample_id=models.CharField(max_length=8,unique=True,editable=False)
    order=models.ForeignKey(LabOrder,on_delete=models.PROTECT,related_name='samples')
    collected_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name='samples_collected')
    collected_at=models.DateTimeField(null=True,blank=True)
    collector_ip=models.GenericIPAddressField(null=True,blank=True)
    collector_browser=models.CharField(max_length=255,blank=True)
    specimen_type=models.CharField(max_length=80,blank=True,help_text='Snapshot of specimen type at collection.')
    status=models.CharField(max_length=24,choices=STATUS_CHOICES,default='PENDING_COLLECTION')
    recollection_of=models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT,related_name='recollections')
    centre=models.ForeignKey(Centre,on_delete=models.PROTECT,related_name='samples')
    rejection_reason=models.TextField(blank=True)
    disposition=models.CharField(max_length=12,choices=DISPOSITIONS,blank=True,default='')
    corrective_action=models.TextField(blank=True,help_text='Corrective action taken after rejection or unsuitable sample.')
    rejected_by=models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='samples_rejected',
    )
    rejected_at=models.DateTimeField(null=True,blank=True)
    def save(self,*args,**kwargs):
        if not self.sample_id:
            with transaction.atomic():
                config=SampleCodeConfig.objects.select_for_update().get(centre=self.centre,is_active=True)
                dept=self.order.test.department_code
                group=self.order.test.service_group_code
                if not (dept.isdigit() and group.isdigit()): raise ValidationError('Department and service group codes must be single digits.')
                key=f'sample-{config.numeric_code}-{dept}-{group}'
                counter,_=SequenceCounter.objects.select_for_update().get_or_create(key=key)
                counter.value+=1; counter.save(update_fields=['value'])
                if counter.value > 99999: raise ValidationError('Sample sequence exhausted for this centre/department/service group.')
                self.sample_id=f'{config.numeric_code}{dept}{group}{counter.value:05d}'
                super().save(*args,**kwargs)
        else: super().save(*args,**kwargs)
    @property
    def patient(self): return self.order.visit.patient
    def __str__(self): return self.sample_id

class SampleActivity(TimeStampedModel):
    sample=models.ForeignKey(Sample,on_delete=models.PROTECT,related_name='activities')
    action=models.CharField(max_length=40)
    from_status=models.CharField(max_length=24,blank=True)
    to_status=models.CharField(max_length=24,blank=True)
    note=models.TextField(blank=True)
    performed_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL)
    ip_address=models.GenericIPAddressField(null=True,blank=True)
    browser=models.CharField(max_length=255,blank=True)
    class Meta: ordering=['created_at']


class SampleBarcodePrint(TimeStampedModel):
    """Print history for sample barcodes — does not alter the sample lifecycle."""
    SOURCES = [
        ('LABEL_PAGE', 'Label page'),
        ('AUTO_PRINT', 'Auto-print after collect'),
        ('API', 'API'),
        ('MANUAL', 'Manual record'),
    ]
    sample = models.ForeignKey(Sample, on_delete=models.PROTECT, related_name='barcode_prints')
    barcode_value = models.CharField(max_length=32, help_text='Value encoded in the barcode (usually sample_id).')
    printed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='sample_barcode_prints',
    )
    printed_at = models.DateTimeField(default=timezone.now)
    source = models.CharField(max_length=16, choices=SOURCES, default='LABEL_PAGE')
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    browser = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-printed_at']

    def __str__(self):
        return f'{self.barcode_value} @ {self.printed_at}'

class SampleBatch(TimeStampedModel):
    STATUS_CHOICES=[('OPEN','Open'),('DISPATCHED','Dispatched'),('RECEIVED','Received'),('CLOSED','Closed')]
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    batch_code=models.CharField(max_length=32,unique=True,editable=False)
    centre=models.ForeignKey(Centre,on_delete=models.PROTECT,related_name='sample_batches')
    department=models.CharField(
        max_length=80, blank=True, default='',
        help_text='Derived label (single department or MIXED). Batches are scoped by centre, not department.',
    )
    status=models.CharField(max_length=12,choices=STATUS_CHOICES,default='OPEN')
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL,related_name='batches_created')
    dispatched_at=models.DateTimeField(null=True,blank=True)
    received_at=models.DateTimeField(null=True,blank=True)
    received_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name='batches_received')
    receive_temperature=models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        help_text='Recorded temperature (°C) when the batch was received at the department.',
    )
    receive_comments=models.TextField(blank=True, default='')
    def save(self,*args,**kwargs):
        if not self.batch_code:
            with transaction.atomic():
                counter,_=SequenceCounter.objects.select_for_update().get_or_create(key=f'batch-{self.centre.code}')
                counter.value+=1; counter.save(update_fields=['value'])
                self.batch_code=f'{self.centre.code}-B{counter.value:07d}'
        super().save(*args,**kwargs)
    def __str__(self): return self.batch_code

class BatchSample(TimeStampedModel):
    RECEIVE_DISPOSITIONS=[
        ('PENDING','Pending'),
        ('SCANNED','Scanned'),
        ('ACCEPTED','Accepted'),
        ('MISSING','Missing'),
        ('REJECTED','Rejected'),
        ('HOLD','Hold'),
    ]
    batch=models.ForeignKey(SampleBatch,on_delete=models.PROTECT,related_name='items')
    sample=models.ForeignKey(Sample,on_delete=models.PROTECT,related_name='batch_memberships')
    added_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL)
    receive_disposition=models.CharField(max_length=12,choices=RECEIVE_DISPOSITIONS,default='PENDING')
    remarks=models.CharField(max_length=255,blank=True,default='')
    scanned_at=models.DateTimeField(null=True,blank=True)
    scanned_by=models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='batch_samples_scanned',
    )
    class Meta: constraints=[models.UniqueConstraint(fields=['batch','sample'],name='uniq_sample_per_batch')]

class SampleProcessing(TimeStampedModel):
    sample=models.ForeignKey(Sample,on_delete=models.PROTECT,related_name='processing_records')
    action=models.CharField(max_length=100)
    notes=models.TextField(blank=True)
    performed_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL)
    started_at=models.DateTimeField(default=timezone.now)
    completed_at=models.DateTimeField(null=True,blank=True)

class UnitOfMeasure(TimeStampedModel):
    """Laboratory unit of measurement. Parameters pick one; the symbol is copied onto the parameter."""
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=80)
    symbol = models.CharField(max_length=40)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return f'{self.symbol} — {self.name}'


class ParameterMultipleValueSet(TimeStampedModel):
    """Shared list of allowed result values. Parameters can pick one set."""
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120)
    description = models.CharField(max_length=255, blank=True, default='')
    values = models.JSONField(default=list, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name', 'code']

    def __str__(self):
        return f'{self.code} — {self.name}'

    def values_text(self):
        return ','.join(str(item) for item in (self.values or []))


class AnalyticalMethod(TimeStampedModel):
    """Laboratory analytical method. Parameters pick one; the name is copied onto the parameter."""
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=120)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']
        verbose_name = 'analytical method'
        verbose_name_plural = 'analytical methods'

    def __str__(self):
        return self.name


class ParameterGender(TimeStampedModel):
    """Admin-managed gender options for normal-range rows (Male, Female, ALL, …)."""
    code = models.CharField(max_length=20, unique=True)
    name = models.CharField(max_length=40)
    match_sex = models.CharField(
        max_length=1, blank=True, default='',
        help_text='Patient sex match key: M, F, or blank for any / ALL.',
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'name']
        verbose_name = 'parameter gender'
        verbose_name_plural = 'parameter genders'

    def __str__(self):
        return self.name


class TestParameter(TimeStampedModel):
    TEXT_SIZES = [('BIG', 'Big'), ('SMALL', 'Small'), ('SAME', 'Same')]
    RESULT_POSITIONS = [('BENEATH', 'Beneath'), ('BESIDE', 'Beside')]
    RESULT_TYPES = [
        ('NUMBER', 'Numeric with unit'),
        ('TEXT', 'Free-text interpretation'),
        ('CHOICE', 'Single-select'),
        ('MULTI_CHOICE', 'Multi-select'),
        ('BOOLEAN', 'Yes / No'),
        ('QUALITATIVE', 'Qualitative (e.g. Positive/Negative)'),
        ('VALUE_SET', 'Multiple Value Set'),
        ('CALCULATED', 'Calculated parameter'),
        ('TABLE', 'Table / differential row'),
        ('COMMENT', 'Comment / specimen note'),
        ('SECTION', 'Approved report section heading'),
    ]
    test = models.ForeignKey(
        Test, null=True, blank=True, on_delete=models.PROTECT, related_name='parameters',
        help_text='Left empty. A parameter is shared catalogue data and is mapped onto formats.',
    )
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=100)
    result_type = models.CharField(max_length=12, choices=RESULT_TYPES, default='NUMBER')
    unit_of_measure = models.ForeignKey(
        UnitOfMeasure, null=True, blank=True, on_delete=models.PROTECT, related_name='parameters',
    )
    unit = models.CharField(max_length=40, blank=True)
    text_size = models.CharField(max_length=8, choices=TEXT_SIZES, default='SAME')
    result_position = models.CharField(
        max_length=8, choices=RESULT_POSITIONS, default='BENEATH',
        help_text='Where the method prints on the patient result: beside or beneath the parameter, on the right.',
    )
    note = models.CharField(max_length=255, blank=True, default='')
    barcode_suffix = models.CharField(max_length=20, blank=True, default='')
    method = models.ForeignKey(
        AnalyticalMethod, null=True, blank=True, on_delete=models.PROTECT, related_name='parameters',
    )
    method_name = models.CharField(
        max_length=120, blank=True, default='',
        help_text='Denormalised method label frozen into result snapshots.',
    )
    uses_normal_ranges = models.BooleanField(
        default=False,
        help_text='When enabled, the parameter setup shows the multi-row Normal Ranges grid.',
    )
    show_in_report = models.BooleanField(default=True)
    parameter_in_bold = models.BooleanField(default=False)
    decimal_places = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text='Decimal precision for numeric results. Empty = no forced rounding.',
    )
    reference_range = models.CharField(
        max_length=120, blank=True,
        help_text='Legacy display fallback. Prefer age/sex ReferenceRange rows.',
    )
    multiple_value_set = models.ForeignKey(
        'ParameterMultipleValueSet', null=True, blank=True, on_delete=models.PROTECT,
        related_name='parameters',
        help_text='Shared multiple-value set. Its values are copied onto choices.',
    )
    choices = models.JSONField(
        default=list, blank=True,
        help_text='Allowed values for CHOICE / MULTI_CHOICE / QUALITATIVE / VALUE_SET, e.g. ["Positive","Negative"].',
    )
    calculation = models.CharField(
        max_length=255, blank=True,
        help_text='Simple expression using sibling parameter codes, e.g. NEUT_ABS = WBC * NEUT_PCT / 100.',
    )
    section_code = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Group key for differentials / tables (e.g. DIFF).',
    )
    display_order = models.PositiveSmallIntegerField(default=0)
    is_required = models.BooleanField(default=True)
    is_active = models.BooleanField(
        default=True,
        help_text='Turned off when the parameter is removed from the test but past results still reference it.',
    )
    require_comment_if_abnormal = models.BooleanField(default=False)
    critical_comment_required = models.BooleanField(
        default=False,
        help_text='When a critical flag fires, require a documented comment.',
    )

    class Meta:
        ordering = ['display_order', 'name']
        constraints = [models.UniqueConstraint(Lower('code'), name='uniq_parameter_code_ci')]

    def format_test_codes(self):
        codes = []
        seen = set()
        for field in self.template_fields.all():
            test = getattr(getattr(field, 'template', None), 'test', None)
            if test is not None and test.code not in seen:
                seen.add(test.code)
                codes.append(test.code)
        if not codes and self.test_id and self.test.code not in seen:
            codes.append(self.test.code)
        return codes

    def __str__(self):
        return f'{self.code} / {self.name}'


class ResultTemplate(TimeStampedModel):
    STATUS = [
        ('DRAFT', 'Draft'),
        ('PUBLISHED', 'Published'),
        ('RETIRED', 'Retired'),
    ]
    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name='result_templates')
    name = models.CharField(max_length=120)
    version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, choices=STATUS, default='DRAFT')
    report_profile = models.CharField(
        max_length=20, default='LEGACY',
        help_text='LEGACY keeps the current entry form and the current print. Any other profile is opt-in.',
    )
    instructions = models.TextField(blank=True)
    format_code = models.CharField(max_length=20, unique=True, blank=True, default='')
    report_title = models.CharField(max_length=160, blank=True, default='')
    column_caption_1 = models.CharField(max_length=80, blank=True, default='Test')
    column_caption_2 = models.CharField(max_length=80, blank=True, default='Result')
    column_caption_3 = models.CharField(max_length=80, blank=True, default='Units')
    column_caption_4 = models.CharField(max_length=80, blank=True, default='Biological Reference Interval')
    interpretation = models.TextField(blank=True, default='')
    is_default_male = models.BooleanField(default=True)
    is_default_female = models.BooleanField(default=True)
    report_header = models.TextField(blank=True, help_text='Approved header section for clinical reports.')
    report_footer = models.TextField(blank=True, help_text='Approved footer / disclaimer section.')
    is_active = models.BooleanField(default=True)
    published_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='result_templates_published',
    )
    cloned_from = models.ForeignKey(
        'self', null=True, blank=True, on_delete=models.SET_NULL, related_name='clones',
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['test', 'name', 'version'], name='uniq_result_template_version'),
        ]
        ordering = ['test__code', 'name', '-version']

    def __str__(self):
        return f'{self.format_code or self.name} / {self.test.code} v{self.version}'

    def save(self, *args, **kwargs):
        if not self.format_code:
            from core.models import SequenceCounter
            with transaction.atomic():
                counter, _ = SequenceCounter.objects.select_for_update().get_or_create(key='test-format')
                counter.value += 1
                counter.save(update_fields=['value'])
                self.format_code = f'FMT{counter.value:04d}'
        super().save(*args, **kwargs)


class ResultTemplateField(TimeStampedModel):
    """Ordered membership of catalogue parameters in a versioned result template."""
    template = models.ForeignKey(ResultTemplate, on_delete=models.CASCADE, related_name='fields')
    parameter = models.ForeignKey(TestParameter, on_delete=models.PROTECT, related_name='template_fields')
    display_order = models.PositiveSmallIntegerField(default=0)
    is_required = models.BooleanField(
        null=True, blank=True,
        help_text='Override parameter.is_required when set.',
    )
    show_reference_range = models.BooleanField(default=True)
    include_in_report = models.BooleanField(default=True)
    section_label = models.CharField(max_length=120, blank=True)
    is_gross = models.BooleanField(default=False)

    class Meta:
        ordering = ['display_order', 'parameter__name']
        constraints = [
            models.UniqueConstraint(fields=['template', 'parameter'], name='uniq_template_parameter'),
        ]

    def clean(self):
        return None


class ResultTemplateColumn(TimeStampedModel):
    """Ordered print column. Read only when the format profile is not LEGACY."""
    ROLES = [
        ('NAME', 'Parameter name'),
        ('RESULT', 'Result'),
        ('UNIT', 'Unit'),
        ('REFERENCE', 'Reference'),
        ('METHOD', 'Method'),
        ('COMMENT', 'Comment'),
    ]
    template = models.ForeignKey(ResultTemplate, on_delete=models.CASCADE, related_name='columns')
    display_order = models.PositiveSmallIntegerField(default=0)
    role = models.CharField(max_length=16, choices=ROLES)
    caption = models.CharField(max_length=80, blank=True, default='')

    class Meta:
        ordering = ['display_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['template', 'display_order'], name='uniq_template_column_order'),
        ]


class ResultTemplateSection(TimeStampedModel):
    """Narrative block on a format: significance, limitations, gross, microscopy, diagnosis, comment."""
    template = models.ForeignKey(ResultTemplate, on_delete=models.CASCADE, related_name='sections')
    key = models.CharField(max_length=40)
    title = models.CharField(max_length=120)
    body = models.TextField(blank=True, default='')
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'id']
        constraints = [
            models.UniqueConstraint(fields=['template', 'key'], name='uniq_template_section_key'),
        ]


class ParameterHelpValue(TimeStampedModel):
    """Coded help list for a qualitative parameter."""
    parameter = models.ForeignKey(TestParameter, on_delete=models.CASCADE, related_name='help_values')
    code = models.CharField(max_length=40)
    printed_text = models.CharField(max_length=120)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_expected = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'code']
        constraints = [
            models.UniqueConstraint(fields=['parameter', 'code'], name='uniq_parameter_help_code'),
        ]


class ReferenceBand(TimeStampedModel):
    """Category band beside the numeric interval, such as eGFR G1–G5 or HbA1c."""
    parameter = models.ForeignKey(TestParameter, on_delete=models.CASCADE, related_name='reference_bands')
    label = models.CharField(max_length=80)
    low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    display_text = models.CharField(max_length=255, blank=True, default='')
    flag = models.CharField(max_length=20, blank=True, default='')
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['sort_order', 'label']
        constraints = [
            models.UniqueConstraint(fields=['parameter', 'label'], name='uniq_parameter_band_label'),
        ]


class ParameterGroup(TimeStampedModel):
    """Repeatable group on a test, such as one HIV kit."""
    test = models.ForeignKey(Test, on_delete=models.CASCADE, related_name='parameter_groups')
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=120)
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'name']
        constraints = [
            models.UniqueConstraint(fields=['test', 'code'], name='uniq_parameter_group_code'),
        ]


class ParameterGroupField(TimeStampedModel):
    group = models.ForeignKey(ParameterGroup, on_delete=models.CASCADE, related_name='fields')
    code = models.CharField(max_length=40)
    name = models.CharField(max_length=80)
    choices = models.JSONField(default=list, blank=True)
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['display_order', 'name']
        constraints = [
            models.UniqueConstraint(fields=['group', 'code'], name='uniq_group_field_code'),
        ]


class ResultGroupRow(TimeStampedModel):
    """One entered repeat of a parameter group (one kit used on this sample)."""
    result = models.ForeignKey('LabResult', on_delete=models.CASCADE, related_name='group_rows')
    group = models.ForeignKey(ParameterGroup, on_delete=models.PROTECT, related_name='rows')
    sort_order = models.PositiveSmallIntegerField(default=0)
    values = models.JSONField(default=dict, blank=True)
    show_on_report = models.BooleanField(default=True)


class ResultSectionText(TimeStampedModel):
    result = models.ForeignKey('LabResult', on_delete=models.CASCADE, related_name='section_texts')
    key = models.CharField(max_length=40)
    title = models.CharField(max_length=120, blank=True, default='')
    body = models.TextField(blank=True, default='')
    display_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['result', 'key'], name='uniq_result_section_key'),
        ]


class Organism(TimeStampedModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class Antibiotic(TimeStampedModel):
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=160)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class SusceptibilityLine(TimeStampedModel):
    INTERPRETATIONS = [('S', 'Sensitive'), ('I', 'Intermediate'), ('R', 'Resistant')]
    result = models.ForeignKey('LabResult', on_delete=models.CASCADE, related_name='susceptibility_lines')
    organism = models.ForeignKey(Organism, null=True, blank=True, on_delete=models.PROTECT, related_name='lines')
    organism_name = models.CharField(max_length=160, blank=True, default='')
    antibiotic = models.ForeignKey(Antibiotic, null=True, blank=True, on_delete=models.PROTECT, related_name='lines')
    antibiotic_name = models.CharField(max_length=160, blank=True, default='')
    interpretation = models.CharField(max_length=1, blank=True, default='', choices=INTERPRETATIONS)
    mic = models.CharField(max_length=40, blank=True, default='')
    sort_order = models.PositiveSmallIntegerField(default=0)
    show_on_report = models.BooleanField(default=True)


class LabResult(TimeStampedModel):
    STATUS_CHOICES=[('DRAFT','Draft'),('SUBMITTED','Submitted for review'),('REVIEWED','Reviewed'),('AUTHENTICATED','Authenticated'),('RELEASED','Released'),('AMENDED','Amended')]
    id=models.UUIDField(primary_key=True,default=uuid.uuid4,editable=False)
    sample=models.OneToOneField(Sample,on_delete=models.PROTECT,related_name='result')
    template=models.ForeignKey(ResultTemplate,null=True,blank=True,on_delete=models.PROTECT)
    template_version=models.PositiveIntegerField(null=True,blank=True,editable=False)
    configuration_snapshot=models.JSONField(
        default=dict, blank=True,
        help_text='Frozen template, parameters and reference ranges at authentication.',
    )
    status=models.CharField(max_length=20,choices=STATUS_CHOICES,default='DRAFT')
    narrative=models.TextField(blank=True)
    remarks=models.TextField(blank=True, default='')
    instrument_name=models.CharField(max_length=120, blank=True, default='')
    on_hold=models.BooleanField(default=False)
    hold_note=models.TextField(blank=True, default='')
    hold_at=models.DateTimeField(null=True, blank=True)
    held_by=models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='lab_results_held',
    )
    review_skipped=models.BooleanField(
        default=False,
        help_text='Soft-skipped from the active First Review worklist until cleared.',
    )
    auth_on_hold=models.BooleanField(
        default=False,
        help_text='Held on the Authentication desk pending clarification or rework.',
    )
    auth_hold_note=models.TextField(blank=True, default='')
    auth_hold_at=models.DateTimeField(null=True, blank=True)
    auth_held_by=models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='lab_results_auth_held',
    )
    auth_skipped=models.BooleanField(
        default=False,
        help_text='Soft-skipped from the active Authentication worklist until cleared.',
    )
    shared_report=models.BooleanField(
        default=False,
        help_text='When true, the authenticated report may be shared across linked centres/clients.',
    )
    entered_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL,related_name='lab_results_entered')
    reviewed_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name='lab_results_reviewed')
    authenticated_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name='lab_results_authenticated')
    released_by=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,blank=True,on_delete=models.SET_NULL,related_name='lab_results_released')
    entered_at=models.DateTimeField(default=timezone.now)
    reviewed_at=models.DateTimeField(null=True,blank=True)
    authenticated_at=models.DateTimeField(null=True,blank=True)
    released_at=models.DateTimeField(null=True,blank=True)
    version=models.PositiveIntegerField(default=1)

    class Meta:
        permissions = [
            ('authenticate_labresult', 'Can authenticate a laboratory result'),
            ('release_labresult', 'Can release a laboratory result'),
            ('amend_labresult', 'Can amend a released laboratory result'),
            ('modify_lab_result', 'Can return a laboratory result for modification'),
            ('dispatch_lab_result', 'Can dispatch a laboratory result'),
            ('access_lab_batch', 'Can access Laboratory · Batch Generation'),
            ('access_lab_receive', 'Can access Laboratory · Batch Receiving'),
            ('access_lab_process', 'Can access Laboratory · Department Receiving'),
            ('access_lab_entry', 'Can access Laboratory · Result Entry'),
            ('access_lab_review', 'Can access Laboratory · First Review'),
            ('access_lab_auth', 'Can access Laboratory · Authenticate'),
            ('access_lab_release', 'Can access Laboratory · Release'),
            ('access_lab_overview', 'Can access Laboratory · Overview'),
        ]

class ResultValue(TimeStampedModel):
    result=models.ForeignKey(LabResult,on_delete=models.PROTECT,related_name='values')
    parameter=models.ForeignKey(TestParameter,on_delete=models.PROTECT)
    value=models.TextField(blank=True)
    flag=models.CharField(max_length=20,blank=True)
    comment=models.TextField(blank=True)
    reference_display=models.TextField(blank=True, default='')
    show_on_report=models.BooleanField(default=True)
    class Meta: constraints=[models.UniqueConstraint(fields=['result','parameter'],name='uniq_result_parameter')]

class ReferenceRange(TimeStampedModel):
    SEX = [('', 'Any'), ('M', 'Male'), ('F', 'Female')]
    AGE_UNITS = [('YEARS', 'Years'), ('MONTHS', 'Months'), ('DAYS', 'Days')]
    OPERATORS = [
        ('', '—'),
        ('<', '<'),
        ('<=', '≤'),
        ('>', '>'),
        ('>=', '≥'),
        ('=', '='),
        ('BETWEEN', 'Between'),
    ]
    parameter = models.ForeignKey(TestParameter, on_delete=models.CASCADE, related_name='reference_ranges')
    population_label = models.CharField(
        max_length=80, blank=True,
        help_text='Laboratory-approved population label, e.g. Adult, Neonate.',
    )
    gender = models.ForeignKey(
        ParameterGender, null=True, blank=True, on_delete=models.SET_NULL, related_name='reference_ranges',
    )
    sex = models.CharField(max_length=1, blank=True, choices=SEX)
    age_min_amount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    age_min_unit = models.CharField(max_length=8, choices=AGE_UNITS, default='YEARS')
    age_max_amount = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    age_max_unit = models.CharField(max_length=8, choices=AGE_UNITS, default='YEARS')
    age_min_years = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    age_max_years = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True)
    operator = models.CharField(max_length=8, blank=True, default='', choices=OPERATORS)
    low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    abnormal_operator = models.CharField(max_length=8, blank=True, default='', choices=OPERATORS)
    critical_operator = models.CharField(max_length=8, blank=True, default='', choices=OPERATORS)
    approval_operator = models.CharField(max_length=8, blank=True, default='', choices=OPERATORS)
    critical_low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    critical_high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    critical_value_text = models.CharField(max_length=120, blank=True, default='')
    approval_low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    approval_high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    approval_value_text = models.CharField(max_length=120, blank=True, default='')
    verify_low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    verify_high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    verify_range_text = models.CharField(max_length=120, blank=True, default='')
    pan_low = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True,
        help_text='Instrument / analytical floor (Min_Min).',
    )
    pan_high = models.DecimalField(
        max_digits=12, decimal_places=4, null=True, blank=True,
        help_text='Instrument / analytical ceiling (Max_Max).',
    )
    pan_range_text = models.CharField(max_length=120, blank=True, default='')
    app_low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    app_high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    app_flags = models.CharField(max_length=80, blank=True, default='')
    unit = models.CharField(
        max_length=40, blank=True, default='',
        help_text='Optional unit override for this range row (defaults to the parameter unit).',
    )
    display_text = models.TextField(
        blank=True, default='',
        help_text='Printed normal-range wording as rich HTML (bold, lists, multi-line hormone phases, etc.).',
    )
    version = models.PositiveIntegerField(default=1)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['parameter__display_order', 'sort_order', 'sex', 'age_min_years']


class QcMaterial(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    centre = models.ForeignKey(Centre, on_delete=models.PROTECT, related_name='qc_materials')
    test = models.ForeignKey(Test, on_delete=models.PROTECT, related_name='qc_materials')
    name = models.CharField(max_length=120)
    lot_number = models.CharField(max_length=80, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f'{self.name} ({self.lot_number})'


class QcTarget(TimeStampedModel):
    material = models.ForeignKey(QcMaterial, on_delete=models.CASCADE, related_name='targets')
    parameter = models.ForeignKey(TestParameter, on_delete=models.PROTECT)
    low = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)
    high = models.DecimalField(max_digits=12, decimal_places=4, null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['material', 'parameter'], name='uniq_qc_target')]


class QcRun(TimeStampedModel):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    material = models.ForeignKey(QcMaterial, on_delete=models.PROTECT, related_name='runs')
    parameter = models.ForeignKey(TestParameter, on_delete=models.PROTECT)
    value = models.CharField(max_length=80)
    acceptable = models.BooleanField(default=True)
    entered_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    run_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ['-run_at']


class ResultReview(TimeStampedModel):
    result=models.ForeignKey(LabResult,on_delete=models.PROTECT,related_name='reviews')
    action=models.CharField(max_length=24,choices=[
        ('SUBMITTED','Submitted'),('APPROVED','Approved'),('REJECTED','Rejected'),
        ('AUTHENTICATED','Authenticated'),('RELEASED','Released'),('AMENDED','Amended'),
        ('HELD','On hold'),('UNHELD','Hold cleared'),('SKIPPED','Skipped'),('UNSKIPPED','Returned to queue'),
        ('AUTH_HELD','Authentication hold'),('AUTH_UNHELD','Authentication hold cleared'),
        ('AUTH_SKIPPED','Authentication skipped'),('AUTH_UNSKIPPED','Returned to authentication queue'),
    ])
    reviewer=models.ForeignKey(settings.AUTH_USER_MODEL,null=True,on_delete=models.SET_NULL)
    note=models.TextField(blank=True)
    snapshot=models.JSONField(default=dict,blank=True)


class TatPauseReason(TimeStampedModel):
    """Documented reasons that may pause the TAT clock."""
    code = models.CharField(max_length=40, unique=True)
    name = models.CharField(max_length=120)
    pauses_clock = models.BooleanField(
        default=True,
        help_text='When false the reason is logged but does not stop the TAT clock.',
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


class TatRule(TimeStampedModel):
    """Expected turnaround and escalation for a test or service group."""
    CLOCK_START = [
        ('REGISTRATION', 'Visit registration'),
        ('PAYMENT', 'Payment confirmation'),
        ('COLLECTION', 'Sample collection'),
        ('RECEIVE', 'Department receiving'),
    ]
    CLOCK_END = [
        ('RELEASE', 'Controlled result release'),
        ('AUTHENTICATE', 'Result authentication'),
        ('REVIEW', 'First review complete'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    test = models.ForeignKey(
        Test, null=True, blank=True, on_delete=models.CASCADE, related_name='tat_rules',
    )
    service_group = models.ForeignKey(
        ServiceGroup, null=True, blank=True, on_delete=models.CASCADE, related_name='tat_rules',
    )
    department = models.CharField(
        max_length=80, blank=True, default='',
        help_text='Optional department filter when matching service-group rules.',
    )
    clock_start = models.CharField(max_length=20, choices=CLOCK_START, default='PAYMENT')
    clock_end = models.CharField(max_length=20, choices=CLOCK_END, default='RELEASE')
    expected_minutes = models.PositiveIntegerField(
        help_text='Target turnaround in minutes (pause time excluded when pauses are allowed).',
    )
    warning_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Optional early warning threshold. Defaults to 80% of expected.',
    )
    escalation_minutes = models.PositiveIntegerField(
        null=True, blank=True,
        help_text='Minutes after which an overdue escalation alert is raised. Defaults to expected.',
    )
    escalation_roles = models.JSONField(
        default=list, blank=True,
        help_text='Group names notified / responsible for escalation.',
    )
    allow_pause = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.CheckConstraint(
                condition=models.Q(test__isnull=False) | models.Q(service_group__isnull=False),
                name='tat_rule_requires_test_or_group',
            ),
        ]

    def __str__(self):
        target = self.test.code if self.test_id else (self.service_group.name if self.service_group_id else '?')
        return f'{self.name} ({target}: {self.expected_minutes}m)'

    def clean(self):
        if not self.test_id and not self.service_group_id:
            raise ValidationError('Bind the rule to a test or a service group.')
        if self.expected_minutes < 1:
            raise ValidationError({'expected_minutes': 'Expected TAT must be at least one minute.'})


class TatPause(TimeStampedModel):
    """Documented pause on a sample's TAT clock."""
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name='tat_pauses')
    reason = models.ForeignKey(TatPauseReason, on_delete=models.PROTECT, related_name='pauses')
    note = models.TextField(blank=True)
    started_at = models.DateTimeField(default=timezone.now)
    ended_at = models.DateTimeField(null=True, blank=True)
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='tat_pauses_started',
    )
    ended_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='tat_pauses_ended',
    )
    start_ip = models.GenericIPAddressField(null=True, blank=True)
    start_browser = models.CharField(max_length=255, blank=True)
    end_ip = models.GenericIPAddressField(null=True, blank=True)
    end_browser = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ['-started_at']

    @property
    def is_open(self):
        return self.ended_at is None


class TatEscalation(TimeStampedModel):
    """Configurable escalation / overdue alert for a sample."""
    LEVELS = [
        ('WARNING', 'Warning'),
        ('OVERDUE', 'Overdue'),
        ('ESCALATED', 'Escalated'),
    ]
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sample = models.ForeignKey(Sample, on_delete=models.CASCADE, related_name='tat_escalations')
    rule = models.ForeignKey(TatRule, null=True, blank=True, on_delete=models.SET_NULL, related_name='escalations')
    level = models.CharField(max_length=12, choices=LEVELS)
    message = models.CharField(max_length=255, blank=True)
    elapsed_minutes = models.PositiveIntegerField(default=0)
    expected_minutes = models.PositiveIntegerField(default=0)
    fired_at = models.DateTimeField(default=timezone.now)
    acknowledged_at = models.DateTimeField(null=True, blank=True)
    acknowledged_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
        related_name='tat_escalations_acked',
    )
    detail = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-fired_at']
        constraints = [
            models.UniqueConstraint(
                fields=['sample', 'level'],
                condition=models.Q(acknowledged_at__isnull=True),
                name='uniq_open_tat_escalation_level',
            ),
        ]
