from wagtail_headless_seo.images import image_data, serialize_image


def test_default_serializer_matches_contract_image(make_image):
    image = make_image(
        "Team",
        width=4000,
        height=2667,
        description="The team in the studio",
        focal=(1680, 933, 400, 300),
    )
    assert serialize_image(image) == {
        "id": image.pk,
        "src": image.file.url,
        "width": 4000,
        "height": 2667,
        "alt": "The team in the studio",
        "focal_point": {"x": 0.42, "y": 0.3498},
    }
    assert image.file.url.startswith("/media/original_images/")


def test_alt_override_and_decorative_default(make_image):
    image = make_image("Texture")
    assert serialize_image(image)["alt"] == ""
    assert serialize_image(image, alt="A wall")["alt"] == "A wall"
    described = make_image("Wall", description="A wall")
    assert serialize_image(described, alt="")["alt"] == ""


def test_no_focal_point(make_image):
    assert serialize_image(make_image("Plain"))["focal_point"] is None


def test_image_data_passes_none_through():
    assert image_data(None) is None


def test_no_renditions_are_created(make_image):
    image = make_image("Photo")
    serialize_image(image)
    assert not image.renditions.exists()
