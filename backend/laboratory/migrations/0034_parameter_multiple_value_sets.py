import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0033_cells_per_microlitre_unit'),
    ]

    operations = [
        migrations.CreateModel(
            name='ParameterMultipleValueSet',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=20, unique=True)),
                ('name', models.CharField(max_length=120)),
                ('description', models.CharField(blank=True, default='', max_length=255)),
                ('values', models.JSONField(blank=True, default=list)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={
                'ordering': ['name', 'code'],
            },
        ),
        migrations.AddField(
            model_name='testparameter',
            name='multiple_value_set',
            field=models.ForeignKey(
                blank=True,
                help_text='Shared multiple-value set. Its values are copied onto choices.',
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name='parameters',
                to='laboratory.parametermultiplevalueset',
            ),
        ),
    ]
