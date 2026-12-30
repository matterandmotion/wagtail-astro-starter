from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from wagtail import urls as wagtail_urls
from wagtail.admin import urls as wagtailadmin_urls

from core.views import healthz

urlpatterns = [
    path("healthz", healthz, name="healthz"),
    path("api/headless/v1/", include("headless.urls")),
    path("admin/", include(wagtailadmin_urls)),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Page URLs on the CMS host redirect to the frontend (HeadlessMixin on
# pages.models.BasePage), so "View live" in the admin opens the real site.
# Keep this last.
urlpatterns += [path("", include(wagtail_urls))]
