"""Parameters are a shared catalogue. Each test keeps one format that maps them."""
from django.db import migrations, models
from django.db.models.functions import Lower


def _format_code(apps):
    SequenceCounter = apps.get_model('core', 'SequenceCounter')
    counter, _ = SequenceCounter.objects.get_or_create(key='test-format', defaults={'value': 0})
    counter.value += 1
    counter.save(update_fields=['value'])
    return f'FMT{counter.value:04d}'


def share_parameters(apps, schema_editor):
    Test = apps.get_model('laboratory', 'Test')
    TestParameter = apps.get_model('laboratory', 'TestParameter')
    ResultTemplate = apps.get_model('laboratory', 'ResultTemplate')
    ResultTemplateField = apps.get_model('laboratory', 'ResultTemplateField')

    seen = {}
    for param in TestParameter.objects.order_by('id'):
        code = (param.code or '').strip().upper() or f'LP{param.pk}'
        if code in seen:
            code = f'{code[:28]}-{param.pk}'[:40]
        seen[code] = param.pk
        if param.code != code:
            param.code = code
            param.save(update_fields=['code'])

    for test in Test.objects.all():
        template = None
        if test.default_template_id:
            template = ResultTemplate.objects.filter(pk=test.default_template_id, test_id=test.pk).first()
        if template is None:
            template = (
                ResultTemplate.objects.filter(test_id=test.pk, status='PUBLISHED', is_active=True).order_by('-version').first()
                or ResultTemplate.objects.filter(test_id=test.pk).order_by('-version').first()
            )
        if template is None:
            template = ResultTemplate.objects.create(
                test_id=test.pk,
                name='Standard',
                version=1,
                status='PUBLISHED',
                report_title=test.name or '',
                is_active=True,
                format_code=_format_code(apps),
            )
        if test.default_template_id != template.pk:
            Test.objects.filter(pk=test.pk).update(default_template_id=template.pk)
        existing = set(
            ResultTemplateField.objects.filter(template_id=template.pk).values_list('parameter_id', flat=True)
        )
        order = ResultTemplateField.objects.filter(template_id=template.pk).count()
        for param in TestParameter.objects.filter(test_id=test.pk).order_by('display_order', 'id'):
            if param.pk in existing:
                continue
            order += 1
            ResultTemplateField.objects.create(
                template_id=template.pk,
                parameter_id=param.pk,
                display_order=param.display_order or order,
                include_in_report=True,
                show_reference_range=True,
            )


def detach_parameters(apps, schema_editor):
    TestParameter = apps.get_model('laboratory', 'TestParameter')
    TestParameter.objects.exclude(test_id=None).update(test=None)


def flush_deferred_constraints(apps, schema_editor):
    """PostgreSQL queues FK checks until commit. ALTER TABLE cannot run while those checks are pending."""
    if schema_editor.connection.vendor == 'postgresql':
        schema_editor.execute('SET CONSTRAINTS ALL IMMEDIATE')


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0028_testparameter_is_active'),
        ('core', '0001_initial'),
    ]

    operations = [
        migrations.RunPython(share_parameters, migrations.RunPython.noop),
        migrations.RunPython(flush_deferred_constraints, migrations.RunPython.noop),
        migrations.AlterField(
            model_name='testparameter',
            name='test',
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=models.PROTECT,
                related_name='parameters',
                to='laboratory.test',
            ),
        ),
        migrations.RunPython(detach_parameters, migrations.RunPython.noop),
        migrations.RunPython(flush_deferred_constraints, migrations.RunPython.noop),
        migrations.RemoveConstraint(
            model_name='testparameter',
            name='uniq_test_parameter_code',
        ),
        migrations.AddConstraint(
            model_name='testparameter',
            constraint=models.UniqueConstraint(Lower('code'), name='uniq_parameter_code_ci'),
        ),
    ]
