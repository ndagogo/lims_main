from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0029_shared_parameter_catalogue'),
    ]

    operations = [
        migrations.AddField(
            model_name='test',
            name='discipline',
            field=models.CharField(
                default='GENERAL', max_length=32,
                help_text='Desk this test belongs on. GENERAL stays on the existing chemistry worklists.',
            ),
        ),
        migrations.AddField(
            model_name='resulttemplate',
            name='report_profile',
            field=models.CharField(
                default='LEGACY', max_length=20,
                help_text='LEGACY keeps the current entry form and the current print. Any other profile is opt-in.',
            ),
        ),
        migrations.CreateModel(
            name='ResultTemplateColumn',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('display_order', models.PositiveSmallIntegerField(default=0)),
                ('role', models.CharField(choices=[
                    ('NAME', 'Parameter name'), ('RESULT', 'Result'), ('UNIT', 'Unit'),
                    ('REFERENCE', 'Reference'), ('METHOD', 'Method'), ('COMMENT', 'Comment'),
                ], max_length=16)),
                ('caption', models.CharField(blank=True, default='', max_length=80)),
                ('template', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='columns', to='laboratory.resulttemplate')),
            ],
            options={'ordering': ['display_order', 'id']},
        ),
        migrations.AddConstraint(
            model_name='resulttemplatecolumn',
            constraint=models.UniqueConstraint(fields=('template', 'display_order'), name='uniq_template_column_order'),
        ),
        migrations.CreateModel(
            name='ResultTemplateSection',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('key', models.CharField(max_length=40)),
                ('title', models.CharField(max_length=120)),
                ('body', models.TextField(blank=True, default='')),
                ('display_order', models.PositiveSmallIntegerField(default=0)),
                ('template', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='sections', to='laboratory.resulttemplate')),
            ],
            options={'ordering': ['display_order', 'id']},
        ),
        migrations.AddConstraint(
            model_name='resulttemplatesection',
            constraint=models.UniqueConstraint(fields=('template', 'key'), name='uniq_template_section_key'),
        ),
        migrations.CreateModel(
            name='ParameterHelpValue',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40)),
                ('printed_text', models.CharField(max_length=120)),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('is_expected', models.BooleanField(default=False)),
                ('is_active', models.BooleanField(default=True)),
                ('parameter', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='help_values', to='laboratory.testparameter')),
            ],
            options={'ordering': ['sort_order', 'code']},
        ),
        migrations.AddConstraint(
            model_name='parameterhelpvalue',
            constraint=models.UniqueConstraint(fields=('parameter', 'code'), name='uniq_parameter_help_code'),
        ),
        migrations.CreateModel(
            name='ReferenceBand',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('label', models.CharField(max_length=80)),
                ('low', models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True)),
                ('high', models.DecimalField(blank=True, decimal_places=4, max_digits=12, null=True)),
                ('display_text', models.CharField(blank=True, default='', max_length=255)),
                ('flag', models.CharField(blank=True, default='', max_length=20)),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('is_active', models.BooleanField(default=True)),
                ('parameter', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='reference_bands', to='laboratory.testparameter')),
            ],
            options={'ordering': ['sort_order', 'label']},
        ),
        migrations.AddConstraint(
            model_name='referenceband',
            constraint=models.UniqueConstraint(fields=('parameter', 'label'), name='uniq_parameter_band_label'),
        ),
        migrations.CreateModel(
            name='ParameterGroup',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40)),
                ('name', models.CharField(max_length=120)),
                ('display_order', models.PositiveSmallIntegerField(default=0)),
                ('test', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='parameter_groups', to='laboratory.test')),
            ],
            options={'ordering': ['display_order', 'name']},
        ),
        migrations.AddConstraint(
            model_name='parametergroup',
            constraint=models.UniqueConstraint(fields=('test', 'code'), name='uniq_parameter_group_code'),
        ),
        migrations.CreateModel(
            name='ParameterGroupField',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40)),
                ('name', models.CharField(max_length=80)),
                ('choices', models.JSONField(blank=True, default=list)),
                ('display_order', models.PositiveSmallIntegerField(default=0)),
                ('group', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='fields', to='laboratory.parametergroup')),
            ],
            options={'ordering': ['display_order', 'name']},
        ),
        migrations.AddConstraint(
            model_name='parametergroupfield',
            constraint=models.UniqueConstraint(fields=('group', 'code'), name='uniq_group_field_code'),
        ),
        migrations.CreateModel(
            name='ResultGroupRow',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('values', models.JSONField(blank=True, default=dict)),
                ('show_on_report', models.BooleanField(default=True)),
                ('group', models.ForeignKey(on_delete=models.deletion.PROTECT, related_name='rows', to='laboratory.parametergroup')),
                ('result', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='group_rows', to='laboratory.labresult')),
            ],
        ),
        migrations.CreateModel(
            name='ResultSectionText',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('key', models.CharField(max_length=40)),
                ('title', models.CharField(blank=True, default='', max_length=120)),
                ('body', models.TextField(blank=True, default='')),
                ('display_order', models.PositiveSmallIntegerField(default=0)),
                ('result', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='section_texts', to='laboratory.labresult')),
            ],
        ),
        migrations.AddConstraint(
            model_name='resultsectiontext',
            constraint=models.UniqueConstraint(fields=('result', 'key'), name='uniq_result_section_key'),
        ),
        migrations.CreateModel(
            name='Organism',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40, unique=True)),
                ('name', models.CharField(max_length=160)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={'ordering': ['name']},
        ),
        migrations.CreateModel(
            name='Antibiotic',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('code', models.CharField(max_length=40, unique=True)),
                ('name', models.CharField(max_length=160)),
                ('is_active', models.BooleanField(default=True)),
            ],
            options={'ordering': ['name']},
        ),
        migrations.CreateModel(
            name='SusceptibilityLine',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('updated_at', models.DateTimeField(auto_now=True)),
                ('organism_name', models.CharField(blank=True, default='', max_length=160)),
                ('antibiotic_name', models.CharField(blank=True, default='', max_length=160)),
                ('interpretation', models.CharField(blank=True, choices=[('S', 'Sensitive'), ('I', 'Intermediate'), ('R', 'Resistant')], default='', max_length=1)),
                ('mic', models.CharField(blank=True, default='', max_length=40)),
                ('sort_order', models.PositiveSmallIntegerField(default=0)),
                ('show_on_report', models.BooleanField(default=True)),
                ('antibiotic', models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name='lines', to='laboratory.antibiotic')),
                ('organism', models.ForeignKey(blank=True, null=True, on_delete=models.deletion.PROTECT, related_name='lines', to='laboratory.organism')),
                ('result', models.ForeignKey(on_delete=models.deletion.CASCADE, related_name='susceptibility_lines', to='laboratory.labresult')),
            ],
        ),
    ]
