"""SEO, GEO and AEO controls for headless Wagtail sites."""

from importlib.metadata import version

# pyproject.toml holds the version; read it from the installed metadata so there is
# one place to bump it.
__version__ = version("wagtail-headless-seo")
