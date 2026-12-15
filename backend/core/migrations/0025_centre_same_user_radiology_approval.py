from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0024_centre_require_patient_form'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='allow_same_user_radiology_approval',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'YES: the radiologist who reported a result at this centre may also approve it. '
                    'NO: a different radiologist must approve it.'
                ),
            ),
        ),
    ]
