from django.urls import include, path
from wagtail.admin import urls as wagtailadmin_urls

# Headless: Wagtail's page-serving view is deliberately not mounted.
urlpatterns = [path("admin/", include(wagtailadmin_urls))]
