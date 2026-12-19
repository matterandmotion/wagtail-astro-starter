"""The admin refuses images larger than 2560 × 2560 pixels and points to a resizing tool."""

import io
import struct
import zlib

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from PIL import Image as PILImage
from wagtail.images import get_image_model
from wagtail.images.forms import get_image_form, get_image_multi_form
from wagtail.models import Collection

from core.images import SizeLimitedImageField

from .conftest import make_image

TOOL = "https://image-optimizer.matterandmotion.studio/"


def png(size: tuple[int, int]) -> bytes:
    buffer = io.BytesIO()
    PILImage.new("RGB", size, (90, 120, 150)).save(buffer, format="PNG")
    return buffer.getvalue()


def png_header(width: int, height: int) -> bytes:
    """A PNG that only declares its size: enough to be refused before it is decoded."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


def upload_form(content: bytes, name: str = "photo.png"):
    form_class = get_image_form(get_image_model())
    return form_class(
        data={"title": "Photo", "collection": Collection.get_first_root_node().pk},
        files={"file": SimpleUploadedFile(name, content, content_type="image/png")},
        user=None,
    )


@pytest.mark.django_db
class TestUploadLimit:
    def test_an_image_of_exactly_the_maximum_size_is_accepted(self):
        form = upload_form(png((2560, 2560)))
        assert form.is_valid(), form.errors
        image = form.save()
        assert (image.width, image.height) == (2560, 2560)

    @pytest.mark.parametrize("size", [(2561, 10), (10, 2561), (4032, 3024)])
    def test_a_wider_or_taller_image_is_refused_with_the_resizing_tool(self, size):
        form = upload_form(png(size))
        assert not form.is_valid()
        [message] = form.errors["file"]
        assert f"This image is {size[0]} × {size[1]} pixels" in message
        assert "at most 2560 × 2560 pixels" in message
        assert TOOL in message
        assert not get_image_model().objects.exists()

    def test_a_100_megapixel_image_is_refused_without_pillow_warnings(self):
        # Pillow warns over about 89 megapixels; the test settings turn
        # RuntimeWarnings (DecompressionBombWarning is one) into errors.
        form = upload_form(png_header(12000, 9000))
        assert not form.is_valid()
        [message] = form.errors["file"]
        assert "This image is 12000 × 9000 pixels" in message
        assert TOOL in message

    def test_an_image_pillow_will_not_open_is_refused_instead_of_crashing(self):
        # Over about 179 megapixels Pillow raises DecompressionBombError, which
        # Wagtail's own field lets through as a server error.
        form = upload_form(png_header(20000, 10000))
        assert not form.is_valid()
        [message] = form.errors["file"]
        assert "far larger than 2560 × 2560 pixels" in message
        assert TOOL in message

    def test_a_file_over_the_size_limit_also_points_to_the_resizing_tool(self, settings):
        settings.WAGTAILIMAGES_MAX_UPLOAD_SIZE = 1024
        form = upload_form(png((600, 600)) + b"\x00" * 2048)
        assert not form.is_valid()
        [message] = form.errors["file"]
        assert message.startswith("This file is too big")
        assert TOOL in message
        field = upload_form(png((10, 10))).fields["file"]
        assert TOOL in field.error_messages["file_too_large_unknown_size"]

    def test_the_help_text_states_the_limit_and_the_tool(self):
        help_text = upload_form(png((10, 10))).fields["file"].help_text
        assert "Maximum filesize: 50.0" in help_text
        assert "Maximum size: 2560 × 2560 pixels." in help_text
        assert f"Resize larger images first, for example with {TOOL}." in help_text

    def test_without_a_tool_url_the_messages_leave_the_link_out(self, settings):
        settings.IMAGE_RESIZE_TOOL_URL = ""
        form = upload_form(png((2561, 10)))
        assert not form.is_valid()
        [message] = form.errors["file"]
        assert message.endswith("Resize it first, then upload it again.")
        assert "Resize larger images" not in form.fields["file"].help_text

    def test_each_form_gets_its_own_messages(self):
        first = upload_form(png((10, 10))).fields["file"]
        second = upload_form(png((10, 10))).fields["file"]
        assert isinstance(first, SizeLimitedImageField)
        assert first.error_messages["file_too_large"].count(TOOL) == 1
        assert second.error_messages["file_too_large"].count(TOOL) == 1

    def test_editing_an_image_without_a_new_file_is_unaffected(self):
        image = make_image(size=(1200, 800))
        form_class = get_image_form(get_image_model())
        form = form_class(
            data={"title": "Renamed", "collection": image.collection_id},
            instance=image,
            user=None,
        )
        assert form.is_valid(), form.errors

    def test_the_multiple_uploader_edit_form_has_no_file_field(self):
        image = make_image()
        form_class = get_image_multi_form(get_image_model())
        form = form_class(
            data={"title": "Renamed", "collection": image.collection_id},
            instance=image,
            user=None,
        )
        assert "file" not in form.fields
        assert form.is_valid(), form.errors


@pytest.mark.django_db
class TestAdminUploads:
    @pytest.fixture
    def admin(self, client, django_user_model):
        user = django_user_model.objects.create_superuser("admin@example.com", "pw")
        client.force_login(user)
        return client

    def test_the_multiple_uploader_refuses_an_oversized_image(self, admin):
        upload = SimpleUploadedFile("drone.png", png((3000, 2000)), content_type="image/png")
        response = admin.post(reverse("wagtailimages:add_multiple"), {"files[]": upload})
        data = response.json()
        assert data["success"] is False
        assert "This image is 3000 × 2000 pixels" in data["error_message"]
        assert TOOL in data["error_message"]
        assert not get_image_model().objects.exists()

    def test_the_multiple_uploader_page_shows_the_limit(self, admin):
        response = admin.get(reverse("wagtailimages:add_multiple"))
        content = response.content.decode()
        assert "Maximum size: 2560 × 2560 pixels." in content
        assert TOOL in content

    def test_the_multiple_uploader_accepts_an_image_within_the_limit(self, admin):
        upload = SimpleUploadedFile("photo.png", png((2560, 1440)), content_type="image/png")
        response = admin.post(reverse("wagtailimages:add_multiple"), {"files[]": upload})
        assert response.json()["success"] is True
        assert get_image_model().objects.get().width == 2560
