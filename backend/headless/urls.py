from django.urls import path

from .api import views
from .forms_intake import form_submission

app_name = "headless"

urlpatterns = [
    path("manifest", views.manifest, name="manifest"),
    path("entries", views.entries, name="entries"),
    path("globals", views.globals_view, name="globals"),
    path("redirects", views.redirects, name="redirects"),
    path("preview", views.preview, name="preview"),
    path("forms/<int:page_id>/submissions", form_submission, name="form_submission"),
]
