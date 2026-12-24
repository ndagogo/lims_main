from django.db import migrations


def add_catalogue_units(apps, schema_editor):
    from laboratory.uom_seed import ensure_catalogue_units

    ensure_catalogue_units(apps.get_model('laboratory', 'UnitOfMeasure'))


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0031_alter_testparameter_test'),
    ]

    operations = [
        migrations.RunPython(add_catalogue_units, migrations.RunPython.noop),
    ]
