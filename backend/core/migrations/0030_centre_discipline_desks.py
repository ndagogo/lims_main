from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0029_user_notification_prefs'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='allow_histopathology',
            field=models.BooleanField(
                default=True,
                help_text='When on, staff at this centre can open the histopathology desk.',
            ),
        ),
        migrations.AddField(
            model_name='centre',
            name='allow_cytopathology',
            field=models.BooleanField(
                default=True,
                help_text='When on, staff at this centre can open the cytopathology desk.',
            ),
        ),
        migrations.AddField(
            model_name='centre',
            name='allow_microbiology',
            field=models.BooleanField(
                default=True,
                help_text='When on, staff at this centre can open the microbiology desk.',
            ),
        ),
    ]
