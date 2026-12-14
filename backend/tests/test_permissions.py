from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.auth.models import Group, Permission
from django.core.management import call_command

from headless.models import Deployment

migration = import_module("headless.migrations.0005_default_group_permissions")

DEFAULT_GROUPS = ["Editors", "Moderators"]
STARTER_PERMISSIONS = {
    "view_deployment",
    "trigger_deployment",
    "view_formintake",
    "change_formintake",
}


def headless_permissions(group_name: str) -> set[str]:
    group = Group.objects.get(name=group_name)
    return set(
        group.permissions.filter(content_type__app_label="headless").values_list(
            "codename", flat=True
        )
    )


@pytest.mark.django_db
class TestDefaultGroups:
    @pytest.mark.parametrize("group", DEFAULT_GROUPS)
    def test_have_the_starter_permissions_after_migrating(self, group):
        assert headless_permissions(group) == STARTER_PERMISSIONS

    @pytest.mark.parametrize("group", DEFAULT_GROUPS)
    def test_members_can_rebuild_and_review_form_submissions(
        self, group, client, django_user_model
    ):
        user = django_user_model.objects.create_user(email="member@example.com", password="pw")
        user.groups.add(Group.objects.get(name=group))
        client.force_login(user)

        deployments = client.get("/admin/deployments/")
        assert deployments.status_code == 200
        assert b"Rebuild now" in deployments.content
        review = client.get("/admin/form-submissions-to-review/")
        assert review.status_code == 200
        assert review.context["can_review"]

        assert client.post("/admin/deployments/rebuild/").status_code == 302
        assert Deployment.objects.get().requested_by == user

    def test_creates_the_permissions_when_they_do_not_exist_yet(self):
        Permission.objects.filter(content_type__app_label="headless").delete()
        migration.grant(apps, None)
        for group in DEFAULT_GROUPS:
            assert headless_permissions(group) == STARTER_PERMISSIONS

    def test_skips_a_group_that_was_deleted(self):
        Group.objects.get(name="Moderators").delete()
        Group.objects.get(name="Editors").permissions.clear()
        migration.grant(apps, None)
        assert headless_permissions("Editors") == STARTER_PERMISSIONS

    def test_reversing_leaves_other_groups_alone(self):
        managers = Group.objects.create(name="Site managers")
        managers.permissions.add(*Permission.objects.filter(codename__in=STARTER_PERMISSIONS))
        migration.revoke(apps, None)
        for group in DEFAULT_GROUPS:
            assert headless_permissions(group) == set()
        assert headless_permissions("Site managers") == STARTER_PERMISSIONS


@pytest.mark.django_db(transaction=True, serialized_rollback=True)
def test_the_migration_reverses_and_reapplies():
    call_command("migrate", "headless", "0004", verbosity=0)
    for group in DEFAULT_GROUPS:
        assert headless_permissions(group) == set()
    call_command("migrate", "headless", verbosity=0)
    for group in DEFAULT_GROUPS:
        assert headless_permissions(group) == STARTER_PERMISSIONS
