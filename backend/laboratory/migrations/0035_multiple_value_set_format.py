from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0034_parameter_multiple_value_sets'),
    ]

    operations = [
        migrations.AlterField(
            model_name='testparameter',
            name='result_type',
            field=models.CharField(
                choices=[
                    ('NUMBER', 'Numeric with unit'),
                    ('TEXT', 'Free-text interpretation'),
                    ('CHOICE', 'Single-select'),
                    ('MULTI_CHOICE', 'Multi-select'),
                    ('BOOLEAN', 'Yes / No'),
                    ('QUALITATIVE', 'Qualitative (e.g. Positive/Negative)'),
                    ('VALUE_SET', 'Multiple Value Set'),
                    ('CALCULATED', 'Calculated parameter'),
                    ('TABLE', 'Table / differential row'),
                    ('COMMENT', 'Comment / specimen note'),
                    ('SECTION', 'Approved report section heading'),
                ],
                default='NUMBER',
                max_length=12,
            ),
        ),
    ]
