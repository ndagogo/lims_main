from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0022_parameter_normal_ranges'),
    ]

    operations = [
        migrations.AddField(
            model_name='referencerange',
            name='abnormal_operator',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', '—'), ('<', '<'), ('<=', '≤'), ('>', '>'), ('>=', '≥'),
                    ('=', '='), ('BETWEEN', 'Between'),
                ],
                default='',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='critical_operator',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', '—'), ('<', '<'), ('<=', '≤'), ('>', '>'), ('>=', '≥'),
                    ('=', '='), ('BETWEEN', 'Between'),
                ],
                default='',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='approval_operator',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', '—'), ('<', '<'), ('<=', '≤'), ('>', '>'), ('>=', '≥'),
                    ('=', '='), ('BETWEEN', 'Between'),
                ],
                default='',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='critical_value_text',
            field=models.CharField(blank=True, default='', max_length=120),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='approval_low',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='approval_high',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='approval_value_text',
            field=models.CharField(blank=True, default='', max_length=120),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='verify_low',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='verify_high',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='verify_range_text',
            field=models.CharField(blank=True, default='', max_length=120),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='pan_low',
            field=models.DecimalField(
                blank=True, decimal_places=4, help_text='Instrument / analytical floor (Min_Min).',
                max_digits=12, null=True,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='pan_high',
            field=models.DecimalField(
                blank=True, decimal_places=4, help_text='Instrument / analytical ceiling (Max_Max).',
                max_digits=12, null=True,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='pan_range_text',
            field=models.CharField(blank=True, default='', max_length=120),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='app_low',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='app_high',
            field=models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='app_flags',
            field=models.CharField(blank=True, default='', max_length=80),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='unit',
            field=models.CharField(
                blank=True, default='',
                help_text='Optional unit override for this range row (defaults to the parameter unit).',
                max_length=40,
            ),
        ),
    ]
