"""Generated content for measuring the backend and the frontend build at scale.

`manage.py seed_benchmark --pages N` adds N leaf pages to the demo site: 60 %
standard pages in sections of 50, 40 % articles in journals of 250, plus the
section and journal pages that hold them. Bodies are realistic in shape (rich
text with page, document and image references, and every block type), and a
small, fixed set of images and authors is reused, so nothing is uploaded N
times. Output is deterministic for a given N.
"""

import datetime
import io
import math
import random

from django.core.files.base import ContentFile
from django.core.files.images import ImageFile
from django.db import transaction
from PIL import Image as PILImage
from wagtail.documents import get_document_model
from wagtail.images import get_image_model
from wagtail.models import Page, ReferenceIndex, Site

from .models import ArticleIndexPage, ArticlePage, Person, StandardPage

SLUG_PREFIX = "bench-"
SECTION_SIZE = 50
JOURNAL_SIZE = 250
ARTICLE_SHARE = 0.4
IMAGE_COUNT = 24
AUTHOR_COUNT = 8
BATCH_SIZE = 100

WORDS = [
    "light",
    "space",
    "studio",
    "timber",
    "stone",
    "brick",
    "plaster",
    "window",
    "garden",
    "courtyard",
    "kitchen",
    "workshop",
    "morning",
    "texture",
    "colour",
    "detail",
    "craft",
    "material",
    "plan",
    "section",
    "elevation",
    "client",
    "neighbour",
    "street",
    "river",
    "roof",
    "stair",
    "landing",
    "table",
    "shelf",
    "linen",
    "oak",
    "concrete",
    "quiet",
    "warm",
    "open",
    "simple",
    "careful",
    "honest",
    "durable",
    "local",
    "seasonal",
    "natural",
    "generous",
]


def _sentence(rng: random.Random, words: int) -> str:
    text = " ".join(rng.choice(WORDS) for _ in range(words))
    return text[0].upper() + text[1:] + "."


def _paragraph(rng: random.Random, sentences: int = 4) -> str:
    return " ".join(_sentence(rng, rng.randint(8, 16)) for _ in range(sentences))


def _jpeg(size: tuple[int, int], colour: tuple[int, int, int]) -> bytes:
    buffer = io.BytesIO()
    PILImage.new("RGB", size, colour).save(buffer, format="JPEG", quality=80)
    return buffer.getvalue()


def _images():
    image_model = get_image_model()
    images = []
    for number in range(1, IMAGE_COUNT + 1):
        title = f"Benchmark image {number:02d}"
        image = image_model.objects.filter(title=title).first()
        if image is None:
            width, height = (2400, 1600) if number % 3 else (1600, 2000)
            colour = (60 + number * 7, 90 + number * 5, 120 + number * 3)
            data = io.BytesIO(_jpeg((width, height), colour))
            image = image_model(
                title=title,
                description=f"Benchmark photograph {number}",
                file=ImageFile(data, name=f"bench-{number:02d}.jpg"),
                focal_point_x=width // 2,
                focal_point_y=height // 3,
                focal_point_width=width // 5,
                focal_point_height=height // 5,
            )
            image.save()
            ReferenceIndex.create_or_update_for_object(image)
        images.append(image)
    return images


def _authors(images):
    authors = []
    for number in range(1, AUTHOR_COUNT + 1):
        name = f"Benchmark Author {number}"
        author = Person.objects.filter(name=name).first()
        if author is None:
            author = Person.objects.create(
                name=name, role="Designer", image=images[number % len(images)]
            )
            ReferenceIndex.create_or_update_for_object(author)
        authors.append(author)
    return authors


def _document():
    document_model = get_document_model()
    document = document_model.objects.filter(title="Benchmark brochure").first()
    if document is None:
        document = document_model(
            title="Benchmark brochure",
            file=ContentFile(b"%PDF-1.4\n%benchmark\n", name="bench-brochure.pdf"),
        )
        document.save()
        ReferenceIndex.create_or_update_for_object(document)
    return document


def _richtext(rng, link_target: Page, document, image) -> str:
    return (
        f"<p>{_paragraph(rng)} See "
        f'<a linktype="page" id="{link_target.pk}">{link_target.title.lower()}</a>.</p>'
        f'<embed embedtype="image" id="{image.pk}" format="right" alt=""/>'
        f"<h2>{_sentence(rng, 4)[:-1]}</h2>"
        f"<p>{_paragraph(rng)} Download the "
        f'<a linktype="document" id="{document.pk}">brochure</a>.</p>'
        f"<ul><li>{_sentence(rng, 5)}</li><li>{_sentence(rng, 6)}</li></ul>"
    )


def _standard_body(rng, link_target, document, images):
    picks = rng.sample(images, 5)
    content = _richtext(rng, link_target, document, picks[0])
    return [
        {"type": "heading", "value": {"text": _sentence(rng, 5)[:-1], "level": "2"}},
        {"type": "paragraph", "value": {"content": content}},
        {"type": "image", "value": {"image": picks[1].pk, "alt": "", "caption": _sentence(rng, 6)}},
        {"type": "quote", "value": {"text": _paragraph(rng, 2), "attribution": "A client"}},
        {
            "type": "call_to_action",
            "value": {
                "heading": "Start a project",
                "text": _sentence(rng, 10),
                "link": {"page": link_target.pk, "document": None, "url": "", "label": ""},
            },
        },
        {
            "type": "gallery",
            "value": {
                "images": [
                    {"type": "item", "value": {"image": image.pk, "alt": "", "caption": ""}}
                    for image in picks[2:]
                ]
            },
        },
    ]


def _article_body(rng, link_target, document, images):
    picks = rng.sample(images, 2)
    content = _richtext(rng, link_target, document, picks[0])
    return [
        {"type": "paragraph", "value": {"content": content}},
        {"type": "image", "value": {"image": picks[1].pk, "alt": "", "caption": ""}},
        {"type": "quote", "value": {"text": _paragraph(rng, 1), "attribution": ""}},
        {"type": "paragraph", "value": {"content": f"<p>{_paragraph(rng, 6)}</p>"}},
    ]


def _add(parent: Page, page: Page) -> Page:
    """Create and publish `page` under `parent` the way the admin does.

    The reference index is updated here, once, because the bulk load turns off
    its per-save updates (seed_benchmark command).
    """
    page.live = False
    parent.add_child(instance=page)
    page.save_revision().publish()
    ReferenceIndex.create_or_update_for_object(page)
    return page


def seed_benchmark(pages: int, *, progress=None) -> int:
    """Create `pages` leaf pages (and their containers); return how many pages were created."""
    home = Site.objects.get(is_default_site=True).root_page.specific
    if home.get_children().filter(slug__startswith=SLUG_PREFIX).exists():
        raise ValueError("Benchmark content exists already; seed_benchmark needs a fresh database.")

    images = _images()
    authors = _authors(images)
    document = _document()
    articles = round(pages * ARTICLE_SHARE)
    standard = pages - articles

    # (parent, kind, index) for every leaf, grouped under their containers.
    plan = []
    for section_number in range(math.ceil(standard / SECTION_SIZE)):
        count = min(SECTION_SIZE, standard - section_number * SECTION_SIZE)
        plan.append(("section", section_number + 1, count))
    for journal_number in range(math.ceil(articles / JOURNAL_SIZE)):
        count = min(JOURNAL_SIZE, articles - journal_number * JOURNAL_SIZE)
        plan.append(("journal", journal_number + 1, count))

    created = 0
    start_date = datetime.date(2020, 1, 1)
    for kind, number, count in plan:
        rng = random.Random(f"{kind}-{number}")
        with transaction.atomic():
            if kind == "section":
                container = _add(
                    home,
                    StandardPage(
                        title=f"Section {number}",
                        slug=f"{SLUG_PREFIX}section-{number}",
                        intro=_sentence(rng, 12),
                    ),
                )
            else:
                container = _add(
                    home,
                    ArticleIndexPage(
                        title=f"Journal {number}",
                        slug=f"{SLUG_PREFIX}journal-{number}",
                        intro=f"<p>{_sentence(rng, 12)}</p>",
                    ),
                )
        created += 1
        previous: Page = container
        for start in range(0, count, BATCH_SIZE):
            with transaction.atomic():
                for index in range(start, min(start + BATCH_SIZE, count)):
                    rng = random.Random(f"{kind}-{number}-{index}")
                    title = f"{_sentence(rng, 4)[:-1]} {number}-{index + 1}"
                    slug = f"page-{index + 1}"
                    if kind == "section":
                        page = StandardPage(
                            title=title,
                            slug=slug,
                            intro=_paragraph(rng, 2),
                            search_description=_sentence(rng, 18),
                            body=_standard_body(rng, previous, document, images),
                        )
                    else:
                        page = ArticlePage(
                            title=title,
                            slug=slug,
                            date=start_date
                            + datetime.timedelta(days=number * JOURNAL_SIZE + index),
                            excerpt=_sentence(rng, 20),
                            image=rng.choice(images),
                            author=rng.choice(authors),
                            body=_article_body(rng, previous, document, images),
                        )
                    # Each page links to the one before it (or to its container).
                    previous = _add(container, page)
                    created += 1
            if progress:
                progress(created)
    return created
