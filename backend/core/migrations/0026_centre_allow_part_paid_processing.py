from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0025_centre_same_user_radiology_approval'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='allow_part_paid_processing',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'When on, phlebotomy, radiology, and the laboratory can start work on a part-paid bill '
                    'registered at this centre. Result release and dispatch still require full payment. '
                    'Leave off to keep those benches closed until the bill is paid in full.'
                ),
            ),
        ),
    ]
