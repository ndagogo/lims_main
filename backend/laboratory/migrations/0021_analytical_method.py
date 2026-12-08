import django.db.models.deletion
from django.db import migrations, models


def _method_code(name, used):
    base = ''.join(ch for ch in (name or '').upper() if ch.isalnum())[:16] or 'METHOD'
    code = base
    index = 2
    while code in used:
        suffix = str(index)
        code = f'{base[: max(1, 16 - len(suffix))]}{suffix}'
        index += 1
    used.add(code)
    return code


def forwards_backfill_methods(apps, schema_editor):
    AnalyticalMethod = apps.get_model('laboratory', 'AnalyticalMethod')
    TestParameter = apps.get_model('laboratory', 'TestParameter')
    used = set(AnalyticalMethod.objects.values_list('code', flat=True))
    by_name = {row.name.strip().lower(): row for row in AnalyticalMethod.objects.all()}
    for raw in (
        TestParameter.objects.exclude(method_name='')
        .values_list('method_name', flat=True)
        .distinct()
    ):
        name = (raw or '').strip()
        if not name:
            continue
        key = name.lower()
        if key in by_name:
            continue
        method = AnalyticalMethod.objects.create(
            code=_method_code(name, used),
            name=name[:120],
            is_active=True,
        )
        by_name[key] = method
    for param in TestParameter.objects.exclude(method_name='').iterator():
        name = (param.method_name or '').strip()
        if not name:
            continue
        method = by_name.get(name.lower())
        if method and param.method_id != method.pk:
            param.method_id = method.pk
            param.save(update_fields=['method_id'])


def backwards_noop(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0020_first_review_hold_skip'),
    ]

    operations = [
        migrations.CreateModel(
            name='AnalyticalMethod',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=20, unique=True)),
                ('name', models.CharField(max_length=120)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'verbose_name': 'analytical method',
                'verbose_name_plural': 'analytical methods',
                'ordering': ['name'],
            },
        ),
        migrations.AddField(
            model_name='testparameter',
            name='method',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='parameters',
                to='laboratory.analyticalmethod',
            ),
        ),
        migrations.AlterField(
            model_name='testparameter',
            name='method_name',
            field=models.CharField(
                blank=True,
                default='',
                help_text='Denormalised method label frozen into result snapshots.',
                max_length=120,
            ),
        ),
        migrations.AlterField(
            model_name='testparameter',
            name='result_position',
            field=models.CharField(
                choices=[('BENEATH', 'Beneath'), ('BESIDE', 'Beside')],
                default='BENEATH',
                help_text='Where the method prints on the patient result: beside or beneath the parameter, on the right.',
                max_length=8,
            ),
        ),
        migrations.RunPython(forwards_backfill_methods, backwards_noop),
    ]
