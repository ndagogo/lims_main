from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0026_centre_allow_part_paid_processing'),
    ]

    operations = [
        migrations.AddField(
            model_name='centrereportformat',
            name='header_clearance_mm',
            field=models.PositiveSmallIntegerField(
                default=0,
                help_text='Space kept under the letter heading on page 1, in millimetres. 0 fits the heading automatically. Later pages are plain.',
            ),
        ),
        migrations.AddField(
            model_name='centrereportformat',
            name='footer_clearance_mm',
            field=models.PositiveSmallIntegerField(
                default=0,
                help_text='Space kept above the letter footer on page 1, in millimetres. 0 fits the footer automatically. Later pages are plain.',
            ),
        ),
    ]
