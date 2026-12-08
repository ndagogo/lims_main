from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0021_centre_same_user_lifecycle'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='show_centre_name_on_receipt',
            field=models.BooleanField(
                default=True,
                help_text='When off, the centre display name is omitted from payment receipts.',
            ),
        ),
        migrations.CreateModel(
            name='CentreReceiptFormat',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('paper_width', models.CharField(
                    choices=[
                        ('THERMAL_80', 'Thermal 80 mm (most common)'),
                        ('THERMAL_58', 'Thermal 58 mm (compact)'),
                        ('A4', 'A4 / letter sheet'),
                    ],
                    default='THERMAL_80',
                    max_length=12,
                )),
                ('show_org_name', models.BooleanField(default=True)),
                ('show_logo', models.BooleanField(default=True)),
                ('show_address', models.BooleanField(default=True)),
                ('show_contact', models.BooleanField(default=True)),
                ('show_footer', models.BooleanField(default=True)),
                ('logo_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('org_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('name_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('address_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('contact_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('footer_align', models.CharField(
                    choices=[('LEFT', 'Left'), ('CENTER', 'Centre'), ('RIGHT', 'Right')],
                    default='CENTER',
                    max_length=8,
                )),
                ('header_order', models.JSONField(
                    blank=True,
                    default=list,
                    help_text='Ordered list of branding keys: logo, org_name, centre_name, address, contact.',
                )),
                ('body_font_size', models.PositiveSmallIntegerField(default=11)),
                ('margin_mm', models.PositiveSmallIntegerField(default=4)),
                ('compact_mode', models.BooleanField(
                    default=True,
                    help_text='Tighter spacing suited to thermal rolls.',
                )),
                ('centre', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE,
                    related_name='receipt_format',
                    to='core.centre',
                )),
            ],
            options={
                'abstract': False,
            },
        ),
    ]
