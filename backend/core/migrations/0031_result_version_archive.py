# Generated manually for Modified Approval version archives.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0030_centre_discipline_desks'),
        ('patients', '0016_patient_portal_password_must_change'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name='ResultVersionArchive',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('service', models.CharField(choices=[('RADIOLOGY', 'Radiology'), ('LABORATORY', 'Laboratory')], db_index=True, max_length=20)),
                ('object_type', models.CharField(max_length=40)),
                ('object_id', models.CharField(db_index=True, max_length=64)),
                ('version', models.PositiveIntegerField(default=1)),
                ('snapshot', models.JSONField(blank=True, default=dict)),
                ('pdf', models.FileField(blank=True, help_text='PDF copy of the result as it stood when it was returned for modification.', upload_to='result-versions/%Y/%m/')),
                ('actor', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='result_version_archives', to=settings.AUTH_USER_MODEL)),
                ('ledger', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='version_archive', to='core.resultledger')),
                ('visit', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='result_version_archives', to='patients.visit')),
            ],
            options={
                'ordering': ['-created_at'],
            },
        ),
        migrations.AddIndex(
            model_name='resultversionarchive',
            index=models.Index(fields=['service', 'object_id', '-version'], name='core_result_ver_obj_idx'),
        ),
    ]
