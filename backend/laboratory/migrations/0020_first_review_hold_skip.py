from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('laboratory', '0019_result_entry_workbench'),
    ]

    operations = [
        migrations.AddField(
            model_name='labresult',
            name='hold_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='labresult',
            name='hold_note',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AddField(
            model_name='labresult',
            name='held_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='lab_results_held', to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='labresult',
            name='on_hold',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='labresult',
            name='review_skipped',
            field=models.BooleanField(
                default=False,
                help_text='Soft-skipped from the active First Review worklist until cleared.',
            ),
        ),
        migrations.AlterField(
            model_name='resultreview',
            name='action',
            field=models.CharField(
                choices=[
                    ('SUBMITTED', 'Submitted'), ('APPROVED', 'Approved'), ('REJECTED', 'Rejected'),
                    ('AUTHENTICATED', 'Authenticated'), ('RELEASED', 'Released'), ('AMENDED', 'Amended'),
                    ('HELD', 'On hold'), ('UNHELD', 'Hold cleared'), ('SKIPPED', 'Skipped'),
                    ('UNSKIPPED', 'Returned to queue'),
                ],
                max_length=20,
            ),
        ),
    ]
