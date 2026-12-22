from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0004_messaging_gateway'),
    ]

    operations = [
        migrations.AddField(
            model_name='notificationoutbox',
            name='delivery_checked_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='notificationoutbox',
            name='delivery_status',
            field=models.CharField(blank=True, max_length=40),
        ),
        migrations.AddField(
            model_name='notificationoutbox',
            name='provider_reference',
            field=models.CharField(blank=True, max_length=80),
        ),
        migrations.AddField(
            model_name='notificationoutbox',
            name='sender_name',
            field=models.CharField(blank=True, max_length=11),
        ),
    ]
