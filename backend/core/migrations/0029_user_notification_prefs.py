from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0028_result_link_hours'),
    ]

    operations = [
        migrations.AddField(
            model_name='user',
            name='notify_sms',
            field=models.BooleanField(default=True, help_text='Staff consents to SMS notifications.'),
        ),
        migrations.AddField(
            model_name='user',
            name='notify_email',
            field=models.BooleanField(default=False, help_text='Staff consents to email notifications.'),
        ),
        migrations.AddField(
            model_name='user',
            name='notify_whatsapp',
            field=models.BooleanField(default=False, help_text='Staff consents to WhatsApp notifications.'),
        ),
    ]
