import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('laboratory', '0023_reference_range_enterprise_fields'),
    ]

    operations = [
        migrations.AddField(
            model_name='labresult',
            name='auth_on_hold',
            field=models.BooleanField(
                default=False,
                help_text='Held on the Authentication desk pending clarification or rework.',
            ),
        ),
        migrations.AddField(
            model_name='labresult',
            name='auth_hold_note',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='labresult',
            name='auth_hold_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='labresult',
            name='auth_held_by',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='lab_results_auth_held',
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='labresult',
            name='auth_skipped',
            field=models.BooleanField(
                default=False,
                help_text='Soft-skipped from the active Authentication worklist until cleared.',
            ),
        ),
        migrations.AddField(
            model_name='labresult',
            name='shared_report',
            field=models.BooleanField(
                default=False,
                help_text='When true, the authenticated report may be shared across linked centres/clients.',
            ),
        ),
        migrations.AlterField(
            model_name='resultreview',
            name='action',
            field=models.CharField(
                choices=[
                    ('SUBMITTED', 'Submitted'),
                    ('APPROVED', 'Approved'),
                    ('REJECTED', 'Rejected'),
                    ('AUTHENTICATED', 'Authenticated'),
                    ('RELEASED', 'Released'),
                    ('AMENDED', 'Amended'),
                    ('HELD', 'On hold'),
                    ('UNHELD', 'Hold cleared'),
                    ('SKIPPED', 'Skipped'),
                    ('UNSKIPPED', 'Returned to queue'),
                    ('AUTH_HELD', 'Authentication hold'),
                    ('AUTH_UNHELD', 'Authentication hold cleared'),
                    ('AUTH_SKIPPED', 'Authentication skipped'),
                    ('AUTH_UNSKIPPED', 'Returned to authentication queue'),
                ],
                max_length=24,
            ),
        ),
    ]
