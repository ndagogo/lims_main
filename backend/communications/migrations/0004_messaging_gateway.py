import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('communications', '0003_in_app_notifications'),
        ('core', '0027_report_paper_clearance'),
    ]

    operations = [
        migrations.CreateModel(
            name='MessagingGateway',
            fields=[
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('channel', models.CharField(choices=[('SMS', 'SMS'), ('EMAIL', 'Email'), ('WHATSAPP', 'WhatsApp')], max_length=10)),
                ('provider', models.CharField(choices=[('multitexter', 'Multitexter SMS'), ('smtp', 'Email (SMTP)'), ('whatsapp_cloud', 'WhatsApp Cloud API'), ('http', 'Custom HTTPS endpoint')], default='multitexter', max_length=20)),
                ('is_enabled', models.BooleanField(default=False)),
                ('use_organisation_account', models.BooleanField(default=False, help_text='Centre row only. Send with the organisation credentials and this centre’s sender details.')),
                ('auth_mode', models.CharField(choices=[('api_key', 'API key'), ('password', 'Username and password')], default='api_key', max_length=12)),
                ('username', models.CharField(blank=True, max_length=255)),
                ('password_cipher', models.TextField(blank=True)),
                ('api_key_cipher', models.TextField(blank=True)),
                ('send_endpoint', models.CharField(blank=True, max_length=300)),
                ('balance_endpoint', models.CharField(blank=True, max_length=300)),
                ('sender_name', models.CharField(blank=True, max_length=11)),
                ('from_address', models.EmailField(blank=True, max_length=254)),
                ('smtp_port', models.PositiveIntegerField(default=587)),
                ('use_tls', models.BooleanField(default=True)),
                ('force_dnd', models.BooleanField(default=True, help_text='Ask Multitexter to deliver SMS to numbers on Do Not Disturb. The sender name must be approved for this.')),
                ('last_balance', models.CharField(blank=True, max_length=40)),
                ('last_status', models.CharField(blank=True, max_length=240)),
                ('last_checked_at', models.DateTimeField(blank=True, null=True)),
                ('centre', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.CASCADE, related_name='messaging_gateways', to='core.centre')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(condition=models.Q(('centre__isnull', True)), fields=('channel',), name='one_organisation_gateway_per_channel'),
                    models.UniqueConstraint(condition=models.Q(('centre__isnull', False)), fields=('centre', 'channel'), name='one_centre_gateway_per_channel'),
                ],
            },
        ),
    ]
