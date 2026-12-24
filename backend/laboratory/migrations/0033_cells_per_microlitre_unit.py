from django.db import migrations


def add_missing_catalogue_units(apps, schema_editor):
    from laboratory.uom_seed import ensure_catalogue_units

    ensure_catalogue_units(apps.get_model('laboratory', 'UnitOfMeasure'))


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0032_catalogue_units'),
    ]

    operations = [
        migrations.RunPython(add_missing_catalogue_units, migrations.RunPython.noop),
    ]
