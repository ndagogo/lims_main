from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0027_test_interpretation'),
    ]

    operations = [
        migrations.AddField(
            model_name='testparameter',
            name='is_active',
            field=models.BooleanField(
                default=True,
                help_text='Turned off when the parameter is removed from the test but past results still reference it.',
            ),
        ),
    ]
