import pytest
from django.contrib.auth.models import Group, Permission
from django.test import Client
from django.urls import reverse
from wagtail import hooks
from wagtail.admin.menu import settings_menu
from wagtail.models import GroupSitePermission, Site

from tests.conftest import ORIGIN, add_page
from tests.testapp.models import StandardPage
from wagtail_headless_seo.go_live import HOOK_NAME, GoLiveCheck
from wagtail_headless_seo.models import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatus,
    SiteStatusSettings,
)

GO_LIVE_URL = reverse("wagtail_headless_seo:go_live")


@pytest.fixture
def admin_client(client, django_user_model, site):
    user = django_user_model.objects.create_superuser(
        username="admin", email="admin@example.com", password="password"
    )
    client.force_login(user)
    return client


@pytest.fixture
def editor(django_user_model, site):
    """An admin user who may not change the site status."""
    group = Group.objects.create(name="Site editors")
    group.permissions.add(Permission.objects.get(codename="access_admin"))
    user = django_user_model.objects.create_user(
        username="editor", email="editor@example.com", password="password"
    )
    user.groups.add(group)
    return user


def status_of(site):
    return SiteStatusSettings.objects.get(site=site)


# Go-live checklist: permissions


def test_anonymous_users_are_sent_to_login(client, site):
    response = client.get(GO_LIVE_URL)
    assert response.status_code == 302
    assert reverse("wagtailadmin_login") in response["Location"]


def test_editors_without_permission_are_refused(client, editor, production):
    client.force_login(editor)
    # Wagtail answers PermissionDenied in the admin with a redirect and a message.
    for response in (
        client.get(GO_LIVE_URL),
        client.post(GO_LIVE_URL, {"action": "go_live"}),
    ):
        assert response.status_code == 302
        assert response["Location"] == reverse("wagtailadmin_home")
    assert not status_of(production).is_live


def test_site_specific_permission(client, editor, site):
    other = Site.objects.create(
        hostname="other.example.com", root_page=site.root_page, site_name="Other"
    )
    GroupSitePermission.objects.create(
        group=editor.groups.get(),
        site=other,
        permission=Permission.objects.get(codename="change_sitestatussettings"),
    )
    SiteStatusSettings.objects.create(site=site, production_url=ORIGIN)
    SiteStatusSettings.objects.create(
        site=other, production_url="https://other.example.com"
    )
    client.force_login(editor)

    response = client.get(GO_LIVE_URL)
    assert response.status_code == 200
    assert response.context["site"] == other
    assert client.get(GO_LIVE_URL, {"site": site.pk}).status_code == 404

    client.post(GO_LIVE_URL, {"action": "go_live", "site": site.pk})
    assert not status_of(site).is_live
    client.post(GO_LIVE_URL, {"action": "go_live", "site": other.pk})
    assert status_of(other).is_live


# Go-live checklist: behaviour


def test_checklist_shows_builtin_checks(admin_client):
    response = admin_client.get(GO_LIVE_URL)
    assert response.status_code == 200
    checks = response.context["checks"]
    assert [check.passed for check in checks] == [False, False, False, False]
    assert [check.required for check in checks] == [True, False, False, False]
    assert response.context["can_go_live"] is False
    assert b"disabled" in response.content


def test_go_live_is_blocked_by_required_checks(admin_client, site):
    response = admin_client.post(GO_LIVE_URL, {"action": "go_live"}, follow=True)
    assert response.status_code == 200
    assert not SiteStatusSettings.objects.filter(site=site, status="live").exists()
    assert "Complete the required checks" in response.content.decode()


def test_go_live_and_back(admin_client, production, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=True):
        response = admin_client.post(GO_LIVE_URL, {"action": "go_live"})
    assert response.status_code == 302
    status = status_of(production)
    assert status.is_live
    assert len(status.indexnow_key) == 32

    response = admin_client.get(GO_LIVE_URL)
    assert b"return_to_staging" in response.content

    admin_client.post(GO_LIVE_URL, {"action": "return_to_staging"})
    assert status_of(production).status == SiteStatus.STAGING


def test_go_live_requires_csrf_token(production, django_user_model):
    client = Client(enforce_csrf_checks=True)
    client.force_login(
        django_user_model.objects.create_superuser(
            username="admin", email="admin@example.com", password="password"
        )
    )
    assert client.post(GO_LIVE_URL, {"action": "go_live"}).status_code == 403
    assert not status_of(production).is_live


def test_get_does_not_change_status(admin_client, production):
    admin_client.get(GO_LIVE_URL, {"action": "go_live"})
    assert not status_of(production).is_live


def test_host_checks_from_hook(admin_client, production):
    def contact_form(site):
        return GoLiveCheck(
            label="Contact form has a recipient", passed=False, required=True
        )

    def several(site):
        return [GoLiveCheck(label="Analytics configured", passed=True)]

    with (
        hooks.register_temporarily(HOOK_NAME, contact_form),
        hooks.register_temporarily(HOOK_NAME, several),
    ):
        response = admin_client.get(GO_LIVE_URL)
        labels = [str(check.label) for check in response.context["checks"]]
        assert labels[-2:] == ["Contact form has a recipient", "Analytics configured"]
        assert response.context["can_go_live"] is False
        admin_client.post(GO_LIVE_URL, {"action": "go_live"})
        assert not status_of(production).is_live


# Staging banner and menu


def test_staging_banner_on_admin_pages(admin_client, production):
    response = admin_client.get(reverse("wagtailadmin_home"))
    content = response.content.decode()
    assert "headless-seo-banner" in content
    assert 'data-w-teleport-target-value="#main"' in content
    assert "seo-admin.css" in content


def test_banner_names_no_sites(admin_client, production):
    Site.objects.create(
        hostname="unlaunched.example.com",
        root_page=production.root_page,
        site_name="Unlaunched Brand",
    )
    # The login page shows the banner too, to visitors who are not signed in.
    for response in (
        admin_client.get(reverse("wagtailadmin_home")),
        Client().get(reverse("wagtailadmin_login")),
    ):
        content = response.content.decode()
        assert "2 sites are hidden from search engines" in content
        assert "Unlaunched Brand" not in content


def test_no_banner_when_live(admin_client, live):
    response = admin_client.get(reverse("wagtailadmin_home"))
    assert "headless-seo-banner" not in response.content.decode()


def test_settings_menu_items(rf, django_user_model, editor):
    request = rf.get("/admin/")
    request.user = django_user_model.objects.create_superuser(
        username="admin", email="admin@example.com", password="password"
    )
    labels = [str(item.label) for item in settings_menu.menu_items_for_request(request)]
    position = labels.index("Search & social")
    assert labels[position : position + 5] == [
        "Search & social",
        "Organization",
        "AI & crawlers",
        "Site status",
        "Go-live checklist",
    ]

    request.user = editor
    labels = [str(item.label) for item in settings_menu.menu_items_for_request(request)]
    assert "Go-live checklist" not in labels


# Settings forms


@pytest.mark.parametrize(
    "model", [SeoSettings, OrganizationSettings, CrawlerSettings, SiteStatusSettings]
)
def test_settings_pages_render(admin_client, site, model):
    url = reverse(
        "wagtailsettings:edit",
        args=[model._meta.app_label, model._meta.model_name, site.pk],
    )
    assert admin_client.get(url).status_code == 200


def test_status_cannot_be_changed_in_the_settings_form(admin_client, site):
    url = reverse(
        "wagtailsettings:edit",
        args=["wagtail_headless_seo", "sitestatussettings", site.pk],
    )
    response = admin_client.post(
        url, {"status": "live", "production_url": "https://www.example.com/"}
    )
    assert response.status_code == 302
    status = status_of(site)
    assert status.status == SiteStatus.STAGING
    assert status.production_url == ORIGIN


def test_settings_form_shows_validation_errors(admin_client, site):
    url = reverse(
        "wagtailsettings:edit",
        args=["wagtail_headless_seo", "organizationsettings", site.pk],
    )
    response = admin_client.post(
        url,
        {
            "schema_type": "Organization",
            "telephone": "2025550123",
            "opening_hours-count": "0",
        },
    )
    assert response.status_code == 200
    assert "international format" in response.content.decode()


# Page editor


def test_page_editor_shows_counters_and_previews(admin_client, home, production):
    page = add_page(
        home,
        StandardPage(title="About us", slug="about", seo_title="About Example Co" * 5),
    )
    response = admin_client.get(reverse("wagtailadmin_pages:edit", args=[page.pk]))
    assert response.status_code == 200
    content = response.content.decode()
    assert "wagtail_headless_seo/seo-admin.js" in content
    assert 'data-controller="headless-seo-count"' in content
    assert "headless-seo-count__output--over" in content
    assert "www.example.com › about" in content
    assert "Search result preview" in content
    assert "Social media preview" in content


def test_page_create_view_previews_under_the_parent(admin_client, home, production):
    url = reverse("wagtailadmin_pages:add", args=["testapp", "standardpage", home.pk])
    response = admin_client.get(url)
    assert response.status_code == 200
    assert (
        'data-headless-seo-preview-parent-path-value="/"' in response.content.decode()
    )
