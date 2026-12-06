from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('core', '0020_lab_result_template_layout'),
    ]

    operations = [
        migrations.AddField(
            model_name='centre',
            name='allow_same_user_result_lifecycle',
            field=models.BooleanField(
                default=False,
                help_text=(
                    'When enabled, one staff member who holds entry + review + authenticate + release '
                    'privileges may complete the full laboratory result path. Keep off for larger centres '
                    'that require separation of duties.'
                ),
            ),
        ),
    ]
