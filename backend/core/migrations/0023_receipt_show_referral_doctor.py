from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0022_centre_receipt_format'),
    ]

    operations = [
        migrations.AddField(
            model_name='centrereceiptformat',
            name='show_referral_doctor',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'When on, the referring doctor selected at patient registration is printed '
                    'on payment receipts. Off by default. The centre placeholder for an unknown doctor is omitted.'
                ),
            ),
        ),
    ]
