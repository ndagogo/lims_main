from django.db import migrations


STAGE_CODENAMES = [
    'access_lab_batch',
    'access_lab_receive',
    'access_lab_process',
    'access_lab_entry',
    'access_lab_review',
    'access_lab_auth',
    'access_lab_release',
    'access_lab_overview',
]

SCIENTIST_STAGES = [
    'access_lab_batch',
    'access_lab_receive',
    'access_lab_process',
    'access_lab_entry',
    'access_lab_review',
    'access_lab_overview',
]

MANAGER_STAGES = list(STAGE_CODENAMES)


def grant_default_stage_privileges(apps, schema_editor):
    from django.apps import apps as django_apps
    from django.contrib.auth.management import create_permissions

    # AlterModelOptions alone does not insert Permission rows until post_migrate.
    create_permissions(django_apps.get_app_config('laboratory'), verbosity=0)

    Group = apps.get_model('auth', 'Group')
    Permission = apps.get_model('auth', 'Permission')
    ContentType = apps.get_model('contenttypes', 'ContentType')
    LabResult = apps.get_model('laboratory', 'LabResult')
    content_type = ContentType.objects.get_for_model(LabResult)
    perms = {
        perm.codename: perm
        for perm in Permission.objects.filter(content_type=content_type, codename__in=STAGE_CODENAMES)
    }
    scientist, _ = Group.objects.get_or_create(name='Laboratory Scientist')
    manager, _ = Group.objects.get_or_create(name='Lab Manager')
    for code in SCIENTIST_STAGES:
        perm = perms.get(code)
        if perm is not None:
            scientist.permissions.add(perm)
    for code in MANAGER_STAGES:
        perm = perms.get(code)
        if perm is not None:
            manager.permissions.add(perm)


def noop_reverse(apps, schema_editor):
    return None


class Migration(migrations.Migration):

    dependencies = [
        ('laboratory', '0024_authentication_desk'),
        ('auth', '0012_alter_user_first_name_max_length'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.AlterModelOptions(
            name='labresult',
            options={
                'permissions': [
                    ('authenticate_labresult', 'Can authenticate a laboratory result'),
                    ('release_labresult', 'Can release a laboratory result'),
                    ('amend_labresult', 'Can amend a released laboratory result'),
                    ('modify_lab_result', 'Can return a laboratory result for modification'),
                    ('dispatch_lab_result', 'Can dispatch a laboratory result'),
                    ('access_lab_batch', 'Can access Laboratory · Batch Generation'),
                    ('access_lab_receive', 'Can access Laboratory · Batch Receiving'),
                    ('access_lab_process', 'Can access Laboratory · Department Receiving'),
                    ('access_lab_entry', 'Can access Laboratory · Result Entry'),
                    ('access_lab_review', 'Can access Laboratory · First Review'),
                    ('access_lab_auth', 'Can access Laboratory · Authenticate'),
                    ('access_lab_release', 'Can access Laboratory · Release'),
                    ('access_lab_overview', 'Can access Laboratory · Overview'),
                ],
            },
        ),
        migrations.RunPython(grant_default_stage_privileges, noop_reverse),
    ]
