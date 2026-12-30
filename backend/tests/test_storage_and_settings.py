import io
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.core.files.storage import FileSystemStorage
from PIL import Image, features
from storages.backends.s3 import S3Storage

from config.env import require_https_url
from core.storage import IMMUTABLE_CACHE_CONTROL, media_path, r2_storage
from site_settings.models import ImageSettings, TrackingSettings

BACKEND_DIR = Path(__file__).resolve().parent.parent

PRODUCTION_ENV = {
    "WORK_ENV": "production",
    "SECRET_KEY": "test-only-" + "abcdefghijklmnopqrstuvwxyz0123456789" * 2,
    "ALLOWED_HOSTS": "cms.example.com",
    "CSRF_TRUSTED_ORIGINS": "https://cms.example.com",
    "WAGTAILADMIN_BASE_URL": "https://cms.example.com",
    "FRONTEND_URL": "https://www.example.com",
    "DATABASE_NAME": "example",
    "DATABASE_USER": "example",
    "R2_ACCOUNT_ID": "0123456789abcdef",
    "R2_BUCKET": "example-media",
    "R2_ACCESS_KEY_ID": "key-id",
    "R2_SECRET_ACCESS_KEY": "secret",
    "HEADLESS_BUILD_TOKEN": "token",
    "FORMS_SIGNING_SECRET": "signing-secret",
}


def example_env() -> dict[str, str]:
    """The variables in backend/.env.example."""
    lines = (BACKEND_DIR / ".env.example").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))


def run_manage(*args, env):
    clean_env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", ""), **env}
    return subprocess.run(
        [sys.executable, "manage.py", *args],
        cwd=BACKEND_DIR,
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )


class TestProductionSettings:
    def test_refuses_to_start_without_secrets(self):
        result = run_manage("check", env={"WORK_ENV": "production"})
        assert result.returncode != 0
        assert "Missing required environment variables" in result.stderr
        for name in ("SECRET_KEY", "DATABASE_NAME", "R2_BUCKET", "HEADLESS_BUILD_TOKEN"):
            assert name in result.stderr

    def test_reports_a_single_missing_secret(self):
        env = {**PRODUCTION_ENV, "FORMS_SIGNING_SECRET": ""}
        result = run_manage("check", env=env)
        assert result.returncode != 0
        assert "Missing required environment variables: FORMS_SIGNING_SECRET" in result.stderr

    def test_refuses_the_example_frontend_url(self):
        env = {**PRODUCTION_ENV, "FRONTEND_URL": example_env()["FRONTEND_URL"]}
        result = run_manage("check", env=env)
        assert result.returncode != 0
        assert "FRONTEND_URL must be an https:// URL, got 'http://localhost:4321'" in result.stderr

    def test_example_storage_settings_are_placeholders(self):
        """provision.sh blanks `replace-me` values, so production waits for the real ones."""
        example = example_env()
        for name in ("R2_ACCOUNT_ID", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
            assert example[name] == "replace-me", name

    @pytest.mark.parametrize("value", ["https://www.example.com", "https://staging.example:8443"])
    def test_https_urls_are_accepted(self, value):
        require_https_url("FRONTEND_URL", value)

    @pytest.mark.parametrize(
        "value",
        ["http://localhost:4321", "www.example.com", "https://", "https://[::1", "ftp://a.b"],
    )
    def test_other_urls_are_refused(self, value):
        with pytest.raises(ImproperlyConfigured, match="FRONTEND_URL must be an https:// URL"):
            require_https_url("FRONTEND_URL", value)

    def test_deploy_checks_pass_with_all_secrets(self):
        result = run_manage("check", "--deploy", "--fail-level", "WARNING", env=PRODUCTION_ENV)
        assert result.returncode == 0, result.stderr


class TestMediaPaths:
    def test_media_path_is_identical_for_local_and_r2_storage(self):
        name = "original_images/café photo.jpg"
        local_url = FileSystemStorage(location="/tmp/unused", base_url="/media/").url(name)
        options = r2_storage(
            account_id="acc",
            bucket="bucket",
            access_key_id="id",
            secret_access_key="secret",
            frontend_url="https://www.example.com",
        )["OPTIONS"]
        r2_url = S3Storage(**options).url(name)

        assert (
            media_path(SimpleNamespace(name=name)) == "/media/original_images/caf%C3%A9%20photo.jpg"
        )
        assert local_url == media_path(SimpleNamespace(name=name))
        assert r2_url == "https://www.example.com" + media_path(SimpleNamespace(name=name))

    def test_r2_options(self):
        storage = r2_storage(
            account_id="acc",
            bucket="bucket",
            access_key_id="id",
            secret_access_key="secret",
            frontend_url="https://www.example.com",
        )
        options = storage["OPTIONS"]
        assert storage["BACKEND"] == "storages.backends.s3.S3Storage"
        assert options["endpoint_url"] == "https://acc.r2.cloudflarestorage.com"
        assert options["region_name"] == "auto"
        assert options["location"] == "media"
        assert options["file_overwrite"] is False
        assert options["querystring_auth"] is False
        assert options["default_acl"] is None
        assert options["object_parameters"] == {"CacheControl": IMMUTABLE_CACHE_CONTROL}
        config = options["client_config"]
        assert config.request_checksum_calculation == "when_required"
        assert config.response_checksum_validation == "when_required"


@pytest.mark.parametrize(("fmt", "feature"), [("WEBP", "webp"), ("AVIF", "avif")])
def test_pillow_can_encode_modern_formats(fmt, feature):
    assert features.check(feature), f"Pillow was built without {feature} support"
    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), (200, 100, 50)).save(buffer, format=fmt)
    buffer.seek(0)
    assert Image.open(buffer).format == fmt


@pytest.mark.django_db
class TestSettingsValidation:
    @pytest.mark.parametrize(
        ("field", "good", "bad"),
        [
            ("ga4_measurement_id", "G-ABC123XYZ", "UA-1234-1"),
            ("gtm_container_id", "GTM-ABC1234", "GTM-abc"),
            ("meta_pixel_id", "123456789012345", "12345"),
        ],
    )
    def test_tracking_ids(self, field, good, bad):
        tracking = TrackingSettings.load()
        setattr(tracking, field, good)
        tracking.full_clean()
        setattr(tracking, field, bad)
        with pytest.raises(ValidationError) as error:
            tracking.full_clean()
        assert field in error.value.message_dict

    def test_tracking_is_off_by_default(self):
        tracking = TrackingSettings.load()
        assert tracking.consent_enabled is False
        assert not (tracking.ga4_measurement_id or tracking.gtm_container_id)

    @pytest.mark.parametrize(
        ("quality", "valid"), [(49, False), (50, True), (100, True), (101, False)]
    )
    def test_image_quality_range(self, quality, valid):
        settings = ImageSettings.load()
        assert settings.quality == 85
        settings.quality = quality
        if valid:
            settings.full_clean()
        else:
            with pytest.raises(ValidationError):
                settings.full_clean()
