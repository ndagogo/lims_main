from django.core.management.base import BaseCommand

from communications.messaging import DEFAULT_BODIES, DEFAULT_SUBJECTS, template_key, validate_template_text
from communications.models import NotificationTemplate

CHANNELS = ('SMS', 'EMAIL', 'WHATSAPP')
LABELS = {
    'registration-success': 'Registration success',
    'referral-received': 'Referral received',
    'payment-receipt': 'Payment receipt',
    'discount-requested': 'Discount requested',
    'discount-decision': 'Discount decision',
    'sample-recollection': 'Sample recollection',
    'result-authenticated': 'Result authenticated',
    'result-ready': 'Result ready',
    'referral-withdrawal': 'Referral withdrawal',
    'referral-payout': 'Referral payout settled',
    'integration-failure': 'Integration failure',
    'study-assigned': 'Study assigned to radiologist',
}


class Command(BaseCommand):
    help = (
        'Seed notification templates for SMS, email, and WhatsApp. '
        'By default only creates missing keys; use --force to overwrite existing copy.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Overwrite existing template name/subject/body with the built-in defaults.',
        )

    def handle(self, *args, **options):
        force = bool(options.get('force'))
        created = 0
        updated = 0
        skipped = 0
        for event_key, body in DEFAULT_BODIES.items():
            validate_template_text(body)
            validate_template_text(DEFAULT_SUBJECTS.get(event_key, ''))
            for channel in CHANNELS:
                key = template_key(event_key, channel)
                defaults = {
                    'name': f'{LABELS.get(event_key, event_key)} ({channel})',
                    'channel': channel,
                    'subject_template': DEFAULT_SUBJECTS.get(event_key, '') if channel == 'EMAIL' else '',
                    'body_template': body,
                    'is_active': True,
                }
                if force:
                    _, was_created = NotificationTemplate.objects.update_or_create(
                        key=key, defaults=defaults,
                    )
                    if was_created:
                        created += 1
                        self.stdout.write(self.style.SUCCESS(f'created {key}'))
                    else:
                        updated += 1
                        self.stdout.write(self.style.WARNING(f'updated {key}'))
                    continue

                _, was_created = NotificationTemplate.objects.get_or_create(
                    key=key, defaults=defaults,
                )
                if was_created:
                    created += 1
                    self.stdout.write(self.style.SUCCESS(f'created {key}'))
                else:
                    skipped += 1
                    self.stdout.write(f'skipped {key}')

        summary = f'Notification templates ready ({created} new'
        if force:
            summary += f', {updated} overwritten'
        else:
            summary += f', {skipped} left unchanged'
        summary += ').'
        self.stdout.write(self.style.SUCCESS(summary))
