from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0023_receipt_show_referral_doctor'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='require_patient_form',
            field=models.BooleanField(
                default=True,
                help_text=(
                    'When enabled, a scanned registration or referral form must be on the visit before '
                    'result release, dispatch, and referring-doctor remap. Turn off for a centre with no scanner.'
                ),
            ),
        ),
    ]
