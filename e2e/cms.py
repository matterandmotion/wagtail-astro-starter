"""Content changes for the e2e suite, made through Django the way editors make them.

Run from backend/ with the e2e settings (e2e/lib/backend.mjs does this):

    E2E_WORK_DIR=… DJANGO_SETTINGS_MODULE=backend_settings PYTHONPATH=../e2e \\
        uv run python ../e2e/cms.py publish /about/ --title "About the studio"

Pages are published through revisions, as the admin does. After a change the
command runs `manage.py tick`, as the task worker and the tick timer do in
production: Wagtail updates its reference index (which tells the backend what
uses an image or a snippet) in a background task, and the deploy hook is
called from one. Snapshots alone would not need it: the manifest drains them
before answering. `--no-tick` leaves the tasks waiting.

Each command prints one JSON object on its last line of output.
"""

import argparse
import io
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent / "backend"
sys.path.insert(1, str(BACKEND_DIR))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "backend_settings")

import django  # noqa: E402

django.setup()

from django.core.management import call_command  # noqa: E402
from django.test import Client, RequestFactory  # noqa: E402
from django.urls import reverse  # noqa: E402
from wagtail.contrib.forms.models import FormSubmission  # noqa: E402
from wagtail.contrib.redirects.models import Redirect  # noqa: E402
from wagtail.images import get_image_model  # noqa: E402
from wagtail.models import Page, Site  # noqa: E402
from wagtail_headless_seo.models import SiteStatusSettings  # noqa: E402

from pages.models import Person, StandardPage  # noqa: E402
from site_settings.models import FooterSettings  # noqa: E402

EDITOR_EMAIL = "editor@example.com"


def site() -> Site:
    return Site.objects.select_related("root_page").get(is_default_site=True)


def page_at(path: str) -> Page:
    """The specific page at a site path such as /about/ (home is /)."""
    root = site().root_page
    url_path = root.url_path + path.strip("/") + ("/" if path.strip("/") else "")
    return Page.objects.get(url_path=url_path).specific


def editor():
    from django.contrib.auth import get_user_model

    user_model = get_user_model()
    user = user_model.objects.filter(email=EDITOR_EMAIL).first()
    return user or user_model.objects.create_superuser(EDITOR_EMAIL, password=None)


def publish(page: Page) -> None:
    page.save_revision(user=editor()).publish(user=editor())


def richtext_link(page: Page, text: str) -> str:
    return f'<a linktype="page" id="{page.pk}">{text}</a>'


# --- Commands ------------------------------------------------------------------


def cmd_prepare(args):
    editor()
    return {"editor": EDITOR_EMAIL}


def cmd_publish(args):
    page = page_at(args.path)
    if args.title:
        page.title = args.title
    if args.intro:
        page.intro = args.intro
    publish(page)
    return {"id": f"page:{page.pk}", "path": args.path}


def cmd_draft(args):
    page = page_at(args.path)
    page.title = args.title
    page.save_revision(user=editor())
    return {"id": f"page:{page.pk}", "path": args.path}


def cmd_footer(args):
    footer = FooterSettings.load()
    footer.text = args.html
    footer.save()
    return {}


def cmd_person(args):
    person = Person.objects.get(name=args.name)
    person.name = args.rename
    person.save()
    return {"id": person.pk}


def cmd_focal_point(args):
    image = get_image_model().objects.get(title=args.image)
    x, y, width, height = args.area
    image.focal_point_x, image.focal_point_y = x, y
    image.focal_point_width, image.focal_point_height = width, height
    image.save()
    return {"id": image.pk}


def cmd_unpublish(args):
    page = page_at(args.path)
    page.unpublish(user=editor())
    return {"id": f"page:{page.pk}"}


def cmd_add_section(args):
    """A section with one child, linked from the home page's body (no menu entry)."""
    home = page_at("/")
    section = StandardPage(title=args.title, slug=args.slug, intro="What we offer.", live=False)
    home.add_child(instance=section)
    publish(section)
    child = StandardPage(
        title=args.child_title, slug=args.child_slug, intro="One of our services.", live=False
    )
    section.add_child(instance=child)
    publish(child)
    link = f"<p>See {richtext_link(section, 'our services')}.</p>"
    home.body = [*home.body.raw_data, {"type": "paragraph", "value": {"content": link}}]
    publish(home)
    return {"section": f"page:{section.pk}", "child": f"page:{child.pk}"}


def cmd_rename(args):
    page = page_at(args.path)
    page.slug = args.slug
    publish(page)
    return {"id": f"page:{page.pk}"}


def cmd_redirect(args):
    target = page_at(args.to)
    redirect = Redirect.objects.create(
        old_path=Redirect.normalise_path(args.old_path), redirect_page=target, site=site()
    )
    return {"id": redirect.pk}


def cmd_go_live(args):
    """Go live through the SEO package's go-live checklist, as an editor would."""
    client = Client()
    client.force_login(editor())
    response = client.post(
        reverse("wagtail_headless_seo:go_live"), {"action": "go_live", "site": site().pk}
    )
    status = SiteStatusSettings.objects.get(site=site())
    if response.status_code != 302 or status.status != "live":
        raise SystemExit(f"Going live failed: HTTP {response.status_code}, status {status.status}")
    return {"status": status.status, "indexnow_key": status.indexnow_key}


def cmd_preview_url(args):
    """The URL Wagtail's preview panel opens for an unsaved edit (wagtail-headless-preview)."""
    page = page_at(args.path)
    page.title = args.title
    request = RequestFactory().get("/admin/", HTTP_HOST="localhost")
    request.user = editor()
    response = page.serve_preview(request, page.default_preview_mode)
    return {"url": response["Location"]}


def cmd_skipped_redirects(args):
    """The redirects the website leaves out, as the Deployments page lists them."""
    from headless.serializers.redirects import skipped_redirects

    return {
        "skipped": [
            {"old_path": skipped.redirect.old_path, "reason": skipped.reason}
            for skipped in skipped_redirects()
        ]
    }


def cmd_submissions(args):
    page = page_at(args.path)
    submissions = FormSubmission.objects.filter(page=page).order_by("submit_time")
    return {"submissions": [submission.get_data() for submission in submissions]}


COMMANDS = {
    "prepare": (cmd_prepare, []),
    "publish": (cmd_publish, [("path",), ("--title",), ("--intro",)]),
    "draft": (cmd_draft, [("path",), ("--title",)]),
    "footer": (cmd_footer, [("--html",)]),
    "person": (cmd_person, [("name",), ("--rename",)]),
    "focal-point": (cmd_focal_point, [("image",), ("area", {"nargs": 4, "type": int})]),
    "unpublish": (cmd_unpublish, [("path",)]),
    "add-section": (
        cmd_add_section,
        [("--title",), ("--slug",), ("--child-title",), ("--child-slug",)],
    ),
    "rename": (cmd_rename, [("path",), ("slug",)]),
    "redirect": (cmd_redirect, [("old_path",), ("to",)]),
    "go-live": (cmd_go_live, []),
    "preview-url": (cmd_preview_url, [("path",), ("--title",)]),
    "skipped-redirects": (cmd_skipped_redirects, []),
    "submissions": (cmd_submissions, [("path",)]),
}
READ_ONLY = {"preview-url", "skipped-redirects", "submissions"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--no-tick", action="store_true", help="Leave queued tasks waiting.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name, (_handler, arguments) in COMMANDS.items():
        subparser = subparsers.add_parser(name)
        for argument in arguments:
            options = argument[1] if len(argument) > 1 else {}
            subparser.add_argument(argument[0], **options)
    args = parser.parse_args(argv)

    result = COMMANDS[args.command][0](args)
    if not args.no_tick and args.command not in READ_ONLY:
        output = io.StringIO()
        call_command("tick", stdout=output)
        result["tick"] = output.getvalue().strip()
    print(json.dumps(result, default=str))


if __name__ == "__main__":
    main()
