from django.urls import path

from .views import GoLiveView

app_name = "wagtail_headless_seo"

urlpatterns = [
    path("go-live/", GoLiveView.as_view(), name="go_live"),
]
