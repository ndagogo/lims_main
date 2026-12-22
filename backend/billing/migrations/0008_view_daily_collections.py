from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('billing', '0007_centre_phones_banks_receipt_footer_and_price_defaults'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='payment',
            options={
                'permissions': [
                    ('reverse_payment', 'Can reverse a confirmed payment'),
                    ('view_daily_collections', 'Can view daily collections'),
                ],
            },
        ),
    ]
