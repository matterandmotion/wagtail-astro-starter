"""schema.org JSON-LD node builders.

Every builder returns a plain dict without ``@context``: the frontend merges site and
page nodes into one ``{"@context": "https://schema.org", "@graph": [...]}``. Nodes
link to each other by ``@id``:

- ``{origin}/#organization`` and ``{origin}/#website`` on every page;
- ``{page_url}#webpage`` and ``{page_url}#breadcrumb`` for the page itself;
- ``{page_url}#article`` for an article, and so on for extra nodes.

Empty properties are left out (validators prefer a missing property to an empty
one), so callers can pass optional values without checking them first.
"""

from datetime import date, datetime, time, timezone

SCHEMA_CONTEXT = "https://schema.org"


def compact(node):
    """Drop None, empty strings, lists and dicts, recursively.

    A nested node left with nothing but its ``@type`` is dropped too: an empty
    ``{"@type": "PostalAddress"}`` says nothing.
    """
    result = {}
    for key, value in node.items():
        value = _compact_value(value)
        if value is not None:
            result[key] = value
    return result


def _compact_value(value):
    if isinstance(value, dict):
        value = compact(value)
        return None if set(value) <= {"@type"} else value
    if isinstance(value, (list, tuple)):
        items = [_compact_value(item) for item in value]
        return [item for item in items if item is not None] or None
    return None if value == "" else value


def ref(node_id):
    return {"@id": node_id} if node_id else None


def organization_id(origin):
    return f"{origin}/#organization"


def website_id(origin):
    return f"{origin}/#website"


def webpage_id(page_url):
    return f"{page_url}#webpage"


def breadcrumb_id(page_url):
    return f"{page_url}#breadcrumb"


def iso_datetime(value):
    """ISO 8601 in UTC with ``Z`` for datetimes; ``YYYY-MM-DD`` for dates."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.replace(tzinfo=None, microsecond=0).isoformat() + "Z"
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _time(value):
    if isinstance(value, time):
        return value.strftime("%H:%M")
    return value


def image_object(url, *, width=None, height=None, caption=None):
    if not url:
        return None
    return compact(
        {
            "@type": "ImageObject",
            "url": url,
            "contentUrl": url,
            "width": width,
            "height": height,
            "caption": caption,
        }
    )


def postal_address(
    *,
    street_address=None,
    address_locality=None,
    address_region=None,
    postal_code=None,
    address_country=None,
):
    node = compact(
        {
            "@type": "PostalAddress",
            "streetAddress": street_address,
            "addressLocality": address_locality,
            "addressRegion": address_region,
            "postalCode": postal_code,
            "addressCountry": address_country,
        }
    )
    return node if len(node) > 1 else None


def geo_coordinates(latitude, longitude):
    if latitude is None or longitude is None:
        return None
    return {
        "@type": "GeoCoordinates",
        "latitude": float(latitude),
        "longitude": float(longitude),
    }


def opening_hours_specification(days, opens, closes):
    return compact(
        {
            "@type": "OpeningHoursSpecification",
            "dayOfWeek": list(days),
            "opens": _time(opens),
            "closes": _time(closes),
        }
    )


def organization(
    origin,
    *,
    name,
    type="Organization",
    legal_name=None,
    alternate_name=None,
    description=None,
    logo=None,
    image=None,
    email=None,
    telephone=None,
    address=None,
    founding_date=None,
    same_as=(),
    **extra,
):
    """The site's organization. Pass local-business properties (``geo``,
    ``openingHoursSpecification``, ``priceRange``) through ``extra`` only for
    LocalBusiness types; plain organizations do not have them.
    """
    return compact(
        {
            "@type": type,
            "@id": organization_id(origin),
            "name": name,
            "url": f"{origin}/",
            "legalName": legal_name,
            "alternateName": alternate_name,
            "description": description,
            "logo": logo,
            "image": image,
            "email": email,
            "telephone": telephone,
            "address": address,
            "foundingDate": iso_datetime(founding_date),
            "sameAs": list(same_as),
            **extra,
        }
    )


def website(origin, *, name, language=None, description=None, alternate_name=None):
    return compact(
        {
            "@type": "WebSite",
            "@id": website_id(origin),
            "url": f"{origin}/",
            "name": name,
            "alternateName": alternate_name,
            "description": description,
            "inLanguage": language,
            "publisher": ref(organization_id(origin)),
        }
    )


def webpage(
    page_url,
    *,
    origin,
    name,
    type="WebPage",
    description=None,
    language=None,
    image=None,
    date_published=None,
    date_modified=None,
    breadcrumb=True,
    about=None,
    main_entity=None,
    **extra,
):
    return compact(
        {
            "@type": type,
            "@id": webpage_id(page_url),
            "url": page_url,
            "name": name,
            "description": description,
            "inLanguage": language,
            "isPartOf": ref(website_id(origin)),
            "primaryImageOfPage": image,
            "datePublished": iso_datetime(date_published),
            "dateModified": iso_datetime(date_modified),
            "breadcrumb": ref(breadcrumb_id(page_url)) if breadcrumb else None,
            "about": about,
            "mainEntity": main_entity,
            **extra,
        }
    )


def breadcrumb_list(page_url, items):
    """``items`` are ``(name, absolute_url)`` pairs from the home page to this page."""
    return {
        "@type": "BreadcrumbList",
        "@id": breadcrumb_id(page_url),
        "itemListElement": [
            {"@type": "ListItem", "position": position, "name": name, "item": url}
            for position, (name, url) in enumerate(items, start=1)
        ],
    }


def question(name, answer):
    return {
        "@type": "Question",
        "name": name,
        "acceptedAnswer": {"@type": "Answer", "text": answer},
    }


def faq_questions(items):
    """Question nodes for ``(question, answer)`` pairs, skipping incomplete ones."""
    return [question(name, answer) for name, answer in items if name and answer]


def faq_page(page_url, items, *, origin, name=None, language=None):
    """A standalone FAQPage node.

    ``page_seo()`` does not use this: it turns the page node itself into an
    FAQPage. Use it for a page whose questions are not its main content.
    """
    return compact(
        {
            "@type": "FAQPage",
            "@id": f"{page_url}#faq",
            "url": page_url,
            "name": name,
            "inLanguage": language,
            "isPartOf": ref(website_id(origin)),
            "mainEntity": faq_questions(items),
        }
    )


def person_id(origin, key):
    return f"{origin}/#/person/{key}"


def person(
    *,
    name,
    id=None,
    url=None,
    image=None,
    job_title=None,
    description=None,
    works_for=None,
    same_as=(),
    **extra,
):
    return compact(
        {
            "@type": "Person",
            "@id": id,
            "name": name,
            "url": url,
            "image": image,
            "jobTitle": job_title,
            "description": description,
            "worksFor": works_for,
            "sameAs": list(same_as),
            **extra,
        }
    )


def article(
    page_url,
    *,
    origin,
    headline,
    type="Article",
    description=None,
    image=None,
    date_published=None,
    date_modified=None,
    author=None,
    language=None,
    **extra,
):
    """An Article (or BlogPosting, NewsArticle) that is the main entity of its page.

    ``author`` is a Person node, a ``ref()`` to one, or a list of them.
    """
    return compact(
        {
            "@type": type,
            "@id": f"{page_url}#article",
            "headline": headline,
            "description": description,
            "image": image,
            "datePublished": iso_datetime(date_published),
            "dateModified": iso_datetime(date_modified),
            "author": author,
            "publisher": ref(organization_id(origin)),
            "inLanguage": language,
            "mainEntityOfPage": ref(webpage_id(page_url)),
            **extra,
        }
    )
