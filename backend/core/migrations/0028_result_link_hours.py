from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0027_report_paper_clearance'),
    ]

    operations = [
        migrations.AddField(
            model_name='organizationprofile',
            name='result_link_hours',
            field=models.PositiveIntegerField(
                default=2,
                help_text='How long a patient result link stays valid after a result is released or a radiology report is approved.',
            ),
        ),
    ]
