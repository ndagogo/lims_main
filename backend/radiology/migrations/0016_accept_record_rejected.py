from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('radiology', '0015_template_report_sections'),
    ]

    operations = [
        migrations.AlterField(
            model_name='radiologistacceptrecord',
            name='outcome',
            field=models.CharField(
                choices=[
                    ('ACCEPTED', 'Accepted'),
                    ('MISSED', 'Not accepted in time'),
                    ('REJECTED', 'Rejected'),
                ],
                max_length=12,
            ),
        ),
    ]
