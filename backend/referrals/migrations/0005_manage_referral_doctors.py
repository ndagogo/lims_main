from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('referrals', '0004_doctor_centres_bank_marketer'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='referraldoctor',
            options={
                'ordering': ['last_name', 'first_name'],
                'permissions': [
                    ('manage_referral_doctors', 'Can onboard and update referral doctors'),
                ],
            },
        ),
    ]
