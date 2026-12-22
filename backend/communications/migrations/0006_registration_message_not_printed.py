from django.db import migrations

NEW_BODY = (
    'Hi {{ patient_name }}, your visit {{ visit_id }} is registered at {{ centre_name }}. '
    'Your patient portal sign-in name is {{ uhid }}. Sign-in details are sent to your phone and email.'
)


def stop_telling_centres_to_print(apps, schema_editor):
    Template = apps.get_model('communications', 'NotificationTemplate')
    for row in Template.objects.filter(key__startswith='registration-success'):
        if 'print' in (row.body_template or '').lower():
            row.body_template = NEW_BODY
            row.save(update_fields=['body_template'])


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0005_delivery_status'),
    ]

    operations = [
        migrations.RunPython(stop_telling_centres_to_print, migrations.RunPython.noop),
    ]
