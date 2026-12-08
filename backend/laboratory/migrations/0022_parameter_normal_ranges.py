import django.db.models.deletion
from django.db import migrations, models


def seed_genders_and_backfill(apps, schema_editor):
    ParameterGender = apps.get_model('laboratory', 'ParameterGender')
    ReferenceRange = apps.get_model('laboratory', 'ReferenceRange')
    TestParameter = apps.get_model('laboratory', 'TestParameter')
    seeds = [
        ('MALE', 'Male', 'M', 10),
        ('FEMALE', 'Female', 'F', 20),
        ('UNSPECIFIED', 'Un Specified', '', 30),
        ('ALL', 'ALL', '', 40),
    ]
    by_sex = {}
    for code, name, match_sex, sort_order in seeds:
        row, _ = ParameterGender.objects.get_or_create(
            code=code,
            defaults={'name': name, 'match_sex': match_sex, 'sort_order': sort_order, 'is_active': True},
        )
        if match_sex and match_sex not in by_sex:
            by_sex[match_sex] = row
    for param in TestParameter.objects.filter(reference_ranges__is_active=True).distinct().iterator():
        if not param.uses_normal_ranges:
            param.uses_normal_ranges = True
            param.save(update_fields=['uses_normal_ranges'])
    for row in ReferenceRange.objects.all().iterator():
        changed = []
        if row.sex and not row.gender_id and row.sex in by_sex:
            row.gender_id = by_sex[row.sex].pk
            changed.append('gender_id')
        if row.age_min_years is not None and row.age_min_amount is None:
            row.age_min_amount = row.age_min_years
            row.age_min_unit = 'YEARS'
            changed.extend(['age_min_amount', 'age_min_unit'])
        if row.age_max_years is not None and row.age_max_amount is None:
            row.age_max_amount = row.age_max_years
            row.age_max_unit = 'YEARS'
            changed.extend(['age_max_amount', 'age_max_unit'])
        if changed:
            row.save(update_fields=list(dict.fromkeys(changed)))


def backwards_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0021_analytical_method'),
    ]

    operations = [
        migrations.CreateModel(
            name='ParameterGender',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=20, unique=True)),
                ('name', models.CharField(max_length=40)),
                ('match_sex', models.CharField(
                    blank=True, default='',
                    help_text='Patient sex match key: M, F, or blank for any / ALL.',
                    max_length=1,
                )),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'verbose_name': 'parameter gender',
                'verbose_name_plural': 'parameter genders',
                'ordering': ['sort_order', 'name'],
            },
        ),
        migrations.AddField(
            model_name='testparameter',
            name='uses_normal_ranges',
            field=models.BooleanField(
                default=False,
                help_text='When enabled, the parameter setup shows the multi-row Normal Ranges grid.',
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='age_min_amount',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='age_min_unit',
            field=models.CharField(
                choices=[('YEARS', 'Years'), ('MONTHS', 'Months'), ('DAYS', 'Days')],
                default='YEARS',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='age_max_amount',
            field=models.DecimalField(blank=True, decimal_places=2, max_digits=8, null=True),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='age_max_unit',
            field=models.CharField(
                choices=[('YEARS', 'Years'), ('MONTHS', 'Months'), ('DAYS', 'Days')],
                default='YEARS',
                max_length=8,
            ),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='operator',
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
            name='sort_order',
            field=models.PositiveSmallIntegerField(default=0),
        ),
        migrations.AddField(
            model_name='referencerange',
            name='gender',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name='reference_ranges',
                to='laboratory.parametergender',
            ),
        ),
        migrations.AlterField(
            model_name='referencerange',
            name='display_text',
            field=models.TextField(
                blank=True,
                default='',
                help_text='Printed normal-range wording (supports multi-line text for hormones such as progesterone).',
            ),
        ),
        migrations.AlterField(
            model_name='resultvalue',
            name='reference_display',
            field=models.TextField(blank=True, default=''),
        ),
        migrations.AlterModelOptions(
            name='referencerange',
            options={'ordering': ['parameter__display_order', 'sort_order', 'sex', 'age_min_years']},
        ),
        migrations.RunPython(seed_genders_and_backfill, backwards_noop),
    ]
