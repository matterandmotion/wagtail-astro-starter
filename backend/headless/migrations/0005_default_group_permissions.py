from django.apps import apps as global_apps
from django.contrib.auth.management import create_permissions
from django.db import migrations

# Wagtail's default groups. A site may have renamed or deleted them; then
# there is nothing to grant and its operators assign the permissions themselves.
GROUPS = ("Editors", "Moderators")
# The Deployments page with Rebuild now and Full rebuild, and the "Form
# submissions to review" report with Mark as reviewed.
CODENAMES = ("view_deployment", "trigger_deployment", "view_formintake", "change_formintake")


def starter_permissions(apps):
    Permission = apps.get_model("auth", "Permission")
    return list(
        Permission.objects.filter(content_type__app_label="headless", codename__in=CODENAMES)
    )


def grant(apps, schema_editor):
    # Django creates permissions after the whole migrate run (post_migrate),
    # too late for a fresh database; create them now the same way.
    create_permissions(global_apps.get_app_config("headless"), verbosity=0, apps=apps)
    Group = apps.get_model("auth", "Group")
    permissions = starter_permissions(apps)
    for group in Group.objects.filter(name__in=GROUPS):
        group.permissions.add(*permissions)


def revoke(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    permissions = starter_permissions(apps)
    for group in Group.objects.filter(name__in=GROUPS):
        group.permissions.remove(*permissions)


class Migration(migrations.Migration):
    dependencies = [
        ("headless", "0004_form_review_and_trigger_retries"),
        # Creates the Editors and Moderators groups.
        ("wagtailcore", "0002_initial_data"),
        ("auth", "0012_alter_user_first_name_max_length"),
        ("contenttypes", "0002_remove_content_type_name"),
    ]

    operations = [migrations.RunPython(grant, revoke)]
