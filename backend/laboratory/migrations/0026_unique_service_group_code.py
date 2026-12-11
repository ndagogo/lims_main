from django.db import migrations, models


def dedupe_service_group_codes(apps, schema_editor):
    """Keep the earliest group on each digit. Later duplicates take the next free digit."""
    from laboratory.service_group_codes import plan_unique_service_group_codes

    ServiceGroup = apps.get_model('laboratory', 'ServiceGroup')
    Test = apps.get_model('laboratory', 'Test')
    changes = plan_unique_service_group_codes(list(ServiceGroup.objects.all()))
    for pk, new_code in changes.items():
        ServiceGroup.objects.filter(pk=pk).update(code=new_code)
        Test.objects.filter(service_group_id=pk).update(service_group_code=new_code)


def noop_reverse(apps, schema_editor):
    pass


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0025_lab_stage_access_permissions'),
    ]

    operations = [
        migrations.RunPython(dedupe_service_group_codes, noop_reverse),
        migrations.AddConstraint(
            model_name='servicegroup',
            constraint=models.UniqueConstraint(fields=('code',), name='uniq_service_group_code'),
        ),
    ]
