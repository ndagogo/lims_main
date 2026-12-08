from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('patients', '0013_patient_title_catalogue'),
    ]

    operations = [
        migrations.AddField(
            model_name='visit',
            name='care_setting',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', '—'),
                    ('OP', 'Out-patient (OP)'),
                    ('IP', 'In-patient (IP)'),
                    ('DAY', 'Day care'),
                    ('ER', 'Emergency'),
                ],
                default='',
                help_text='In-patient / out-patient / day care / emergency.',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='visit',
            name='ward_name',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='visit',
            name='bed_number',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='visit',
            name='room_number',
            field=models.CharField(blank=True, default='', max_length=40),
        ),
        migrations.AddField(
            model_name='visit',
            name='weight_kg',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
        migrations.AddField(
            model_name='visit',
            name='height_cm',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=6, null=True),
        ),
    ]
