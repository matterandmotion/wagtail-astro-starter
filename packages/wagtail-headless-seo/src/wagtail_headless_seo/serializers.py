"""JSON for headless frontends: per-page SEO, site-wide SEO and site identity.

The output is final: frontends render it as given and only add their own staging
rules (noindex everywhere while ``site.status`` is ``"staging"``).

What the output depends on, for hosts that cache it: ``page_seo()`` reads the page,
its live ancestors (breadcrumbs), its images, ``SeoSettings``, the production URL in
``SiteStatusSettings`` and the Wagtail site's name. ``site_seo()`` reads all four
settings models and the site.
"""

from dataclasses import dataclass

from wagtail.models import Page, Site

from . import jsonld
from .images import image_data
from .models.page import SeoMixin
from .models.settings import (
    CrawlerSettings,
    OrganizationSettings,
    SeoSettings,
    SiteStatusSettings,
    load_settings,
)
from .paths import absolute_url, page_path
from .resolve import (
    default_site,
    production_origin,
    site_for_page,
    site_language,
    site_name,
)
from .robots import build_robots_txt
from .validators import lines, render_title_template


@dataclass(frozen=True)
class SeoContext:
    """What ``SeoMixin.get_structured_data_nodes()`` needs to build linked nodes."""

    site: Site
    origin: str
    path: str
    page_url: str
    language: str

    @property
    def organization_id(self):
        return jsonld.organization_id(self.origin)

    @property
    def website_id(self):
        return jsonld.website_id(self.origin)

    @property
    def webpage_id(self):
        return jsonld.webpage_id(self.page_url)

    @property
    def breadcrumb_id(self):
        return jsonld.breadcrumb_id(self.page_url)

    def absolute_url(self, path_or_url):
        return absolute_url(self.origin, path_or_url)

    def image_object(self, image):
        """A JSON-LD ImageObject for a Wagtail image (None stays None)."""
        return image_node(image, self.origin)


def image_node(image, origin):
    data = image_data(image)
    if data is None:
        return None
    return jsonld.image_object(
        absolute_url(origin, data["src"]), width=data["width"], height=data["height"]
    )


# Page-level resolution. Each step is a small function so the admin previews can show
# exactly what page_seo() will produce.


def _seo_attr(page, name, default=""):
    return getattr(page, name, default) or default


def title_template(page, *, site, seo_settings):
    """The template that builds the page's title when it has no ``seo_title``.

    The home page defaults to the site name alone: its page title (usually
    "Home") tells searchers nothing.
    """
    if page.pk is not None and page.pk == site.root_page_id:
        return seo_settings.home_title_template or "{site_name}"
    return seo_settings.title_template


def resolve_title(page, *, site, seo_settings):
    """``seo_title`` as typed, else the page title through the site's title template."""
    if title := _seo_attr(page, "seo_title").strip():
        return title
    template = title_template(page, site=site, seo_settings=seo_settings)
    return render_title_template(
        template, page_title=page.title, site_name=site_name(site)
    ).strip()


def resolve_description(page, *, seo_settings):
    """``search_description``, else the page model's fallback, else the site default."""
    for value in (
        _seo_attr(page, "search_description"),
        page.get_seo_description_fallback() if isinstance(page, SeoMixin) else "",
        seo_settings.default_description,
    ):
        if value and value.strip():
            return value.strip()
    return ""


def resolve_social_title(page):
    return (
        _seo_attr(page, "social_title").strip()
        or _seo_attr(page, "seo_title").strip()
        or page.title
    )


def resolve_og_image(page, *, seo_settings):
    """Social image, else the page's main image, else the site's default share image."""
    if isinstance(page, SeoMixin):
        image = page.social_image or page.get_seo_image()
        if image is not None:
            return image
    return seo_settings.default_share_image


def resolve_canonical(page, *, origin, page_url):
    override = _seo_attr(page, "canonical_url").strip()
    return absolute_url(origin, override) if override else page_url


def breadcrumbs(page, site=None):
    """``[{"title", "path"}]`` from the site's home page to ``page``, inclusive.

    Ancestors that are not live are skipped, since their URLs lead nowhere. Hosts can
    use this for their own breadcrumb data so it matches the JSON-LD.
    """
    site = site_for_page(page, site)
    ancestors = (
        page.get_ancestors()
        .filter(depth__gte=site.root_page.depth)
        .live()
        .order_by("depth")
    )
    trail = []
    for ancestor in [*ancestors, page]:
        path = page_path(ancestor, site)
        if path is not None:
            trail.append({"title": ancestor.title, "path": path})
    return trail


def page_seo(page, *, site=None):
    """The contract's PageSeo object for ``page``."""
    if not isinstance(page, SeoMixin) and issubclass(
        page.specific_class or Page, SeoMixin
    ):
        page = page.specific
    site = site_for_page(page, site)
    seo_settings = load_settings(SeoSettings, site)
    origin = production_origin(site)
    path = page_path(page, site)
    if path is None:
        raise ValueError(f"{page!r} is not part of the site {site!r}.")
    page_url = origin + path
    context = SeoContext(
        site=site,
        origin=origin,
        path=path,
        page_url=page_url,
        # A preview of a page that was never saved may not have a locale yet.
        language=page.locale.language_code if page.locale_id else site_language(site),
    )

    title = resolve_title(page, site=site, seo_settings=seo_settings)
    description = resolve_description(page, seo_settings=seo_settings)
    canonical = resolve_canonical(page, origin=origin, page_url=page_url)
    robots_index = getattr(page, "robots_index", True)
    robots_follow = getattr(page, "robots_follow", True)
    # A page that names another URL as canonical asks to be represented by it, so it
    # is not listed itself.
    indexable = robots_index and canonical == page_url
    og_image = resolve_og_image(page, seo_settings=seo_settings)

    return {
        "title": title,
        "description": description,
        "canonical": canonical,
        "robots": {"index": robots_index, "follow": robots_follow},
        "og": {
            "type": getattr(page, "seo_og_type", "website"),
            "title": resolve_social_title(page),
            "description": _seo_attr(page, "social_description").strip() or description,
            "image": image_data(og_image),
        },
        "jsonld": page_nodes(page, context, description=description),
        "sitemap": {
            "include": indexable,
            "lastmod": jsonld.iso_datetime(page.last_published_at),
            "images": _sitemap_images(page),
        },
        "llms": {"include": indexable},
    }


def page_nodes(page, context, *, description):
    trail = breadcrumbs(page, context.site)
    has_breadcrumb = len(trail) > 1
    is_home = page.pk is not None and page.pk == context.site.root_page_id

    page_type = getattr(page, "seo_page_type", "WebPage")
    faq_items = page.get_faq_items() if isinstance(page, SeoMixin) else []
    questions = jsonld.faq_questions(faq_items)
    if questions and page_type != "FAQPage":
        # FAQPage is itself a kind of WebPage: the page node takes both types.
        page_type = "FAQPage" if page_type == "WebPage" else [page_type, "FAQPage"]

    nodes = [
        jsonld.webpage(
            context.page_url,
            origin=context.origin,
            type=page_type,
            name=page.title,
            description=description,
            language=context.language,
            # Only an image shown on the page: structured data describes visible
            # content, so neither the social image nor the site default qualifies.
            image=image_node(_main_image(page), context.origin),
            date_published=page.first_published_at,
            date_modified=page.last_published_at,
            breadcrumb=has_breadcrumb,
            about=jsonld.ref(context.organization_id) if is_home else None,
            main_entity=questions or None,
        )
    ]
    if has_breadcrumb:
        nodes.append(
            jsonld.breadcrumb_list(
                context.page_url,
                [(item["title"], context.absolute_url(item["path"])) for item in trail],
            )
        )
    if isinstance(page, SeoMixin):
        nodes.extend(
            jsonld.compact(node) for node in page.get_structured_data_nodes(context)
        )
    return nodes


def _main_image(page):
    return page.get_seo_image() if isinstance(page, SeoMixin) else None


def _sitemap_images(page):
    if not isinstance(page, SeoMixin):
        return []
    return [image_data(image)["src"] for image in page.get_seo_sitemap_images()]


def site_seo(site=None):
    """The contract's ``globals.seo`` object."""
    site = site or default_site()
    seo_settings = load_settings(SeoSettings, site)
    status = load_settings(SiteStatusSettings, site)
    crawlers = load_settings(CrawlerSettings, site)
    organization = load_settings(OrganizationSettings, site)
    origin = production_origin(site, status)
    return {
        "site_name": site_name(site),
        "default_og_image": image_data(seo_settings.default_share_image),
        "twitter_site": seo_settings.twitter_site or None,
        "verification": {
            "google": seo_settings.google_site_verification or None,
            "bing": seo_settings.bing_site_verification or None,
            "facebook": seo_settings.facebook_domain_verification or None,
        },
        "jsonld": site_nodes(site, origin, seo_settings, organization),
        "robots_txt": build_robots_txt(status, crawlers, origin),
        "llms": {
            "summary": crawlers.llms_summary.strip(),
            "details": crawlers.llms_details.strip(),
        },
        "indexnow_key": (status.indexnow_key or None) if status.is_live else None,
    }


def site_nodes(site, origin, seo_settings, organization):
    name = site_name(site)
    local_business = {}
    if organization.is_local_business:
        local_business = {
            "geo": jsonld.geo_coordinates(
                organization.latitude, organization.longitude
            ),
            "openingHoursSpecification": [
                jsonld.opening_hours_specification(
                    block.value["days"], block.value["opens"], block.value["closes"]
                )
                for block in organization.opening_hours
            ],
            "priceRange": organization.price_range,
        }
    logo = image_node(organization.logo, origin)
    return [
        jsonld.organization(
            origin,
            type=organization.schema_type,
            name=organization.name or name,
            legal_name=organization.legal_name,
            alternate_name=organization.alternate_name,
            description=organization.description,
            logo=logo,
            image=image_node(seo_settings.default_share_image, origin) or logo,
            email=organization.email,
            telephone=organization.telephone,
            address=jsonld.postal_address(
                street_address=organization.street_address,
                address_locality=organization.address_locality,
                address_region=organization.address_region,
                postal_code=organization.postal_code,
                address_country=organization.address_country,
            ),
            founding_date=organization.founding_date,
            same_as=lines(organization.same_as),
            **local_business,
        ),
        jsonld.website(
            origin,
            name=name,
            language=site_language(site),
            description=seo_settings.default_description,
        ),
    ]


def site_identity(site=None):
    """The contract's ``globals.site`` object."""
    site = site or default_site()
    status = load_settings(SiteStatusSettings, site)
    return {
        "name": site_name(site),
        "status": str(status.status),
        "production_url": production_origin(site, status),
        "language": site_language(site),
    }
