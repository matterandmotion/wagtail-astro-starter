import secrets

from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models, transaction
from django.utils.translation import gettext_lazy as _
from wagtail.admin.panels import FieldPanel, MultiFieldPanel
from wagtail.contrib.settings.models import BaseSiteSetting, register_setting
from wagtail.fields import StreamField
from wagtail.images import get_image_model_string

from .. import validators
from ..blocks import OpeningHoursBlock
from ..signals import seo_settings_changed, site_status_changed
from ..widgets import CharacterCountTextarea

# Settings menu positions: after Wagtail's own items, and next to each other.
MENU_ORDER = 900


class TrackedSiteSetting(BaseSiteSetting):
    """Site setting that announces real changes through ``seo_settings_changed``.

    Saving a form without changes sends nothing. That matters because host projects
    typically answer the signal with a full rebuild of the site.
    """

    class Meta:
        abstract = True

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        # **kwargs: Django 6.1 added fetch_mode; 5.2 does not pass it.
        instance = super().from_db(db, field_names, values, **kwargs)
        instance._stored_values = instance._tracked_values()
        return instance

    def _tracked_values(self):
        return {
            field.name: field.value_to_string(self)
            for field in self._meta.concrete_fields
            if not field.primary_key and field.name != "site"
        }

    def save(self, *args, **kwargs):
        before = None if self._state.adding else getattr(self, "_stored_values", None)
        if before is None:
            # A new row replaces the defaults that were in effect until now.
            before = type(self)()._tracked_values()
        super().save(*args, **kwargs)
        after = self._tracked_values()
        self._stored_values = after
        changed = sorted(name for name, value in after.items() if before[name] != value)
        if changed:
            self.on_change(before, changed)

    def on_change(self, before, changed_fields):
        send_on_commit(
            seo_settings_changed,
            sender=type(self),
            instance=self,
            site=self.site,
            changed_fields=changed_fields,
        )


def send_on_commit(signal, **kwargs):
    """Send ``signal`` once the current transaction commits.

    Receivers that fail are logged instead of breaking a save that has already
    been committed. The callback is a named function rather than a
    ``functools.partial`` because Django 5.2 logs such failures by
    ``__qualname__``, which partial objects lack.
    """

    def send():
        signal.send(**kwargs)

    transaction.on_commit(send, robust=True)


def load_settings(model, site):
    """The site's settings object, without creating a database row for it.

    ``BaseSiteSetting.for_site()`` inserts a row on first access; serializers run
    inside read-only API requests, where an unsaved instance carrying the defaults
    is just as good.
    """
    return model.base_queryset().filter(site=site).first() or model(site=site)


@register_setting(icon="search", order=MENU_ORDER)
class SeoSettings(TrackedSiteSetting):
    title_template = models.CharField(
        _("title template"),
        max_length=255,
        default="{page_title} | {site_name}",
        validators=[validators.validate_title_template],
        help_text=_(
            "Builds the title tag of pages without their own. Use {page_title} and "
            "{site_name}."
        ),
    )
    home_title_template = models.CharField(
        _("home page title template"),
        max_length=255,
        blank=True,
        validators=[validators.validate_home_title_template],
        help_text=_(
            "Optional, for the home page only, such as “{site_name}: design studio "
            "in Dhaka”. Leave blank to use the site name alone."
        ),
    )
    default_description = models.TextField(
        _("default description"),
        blank=True,
        help_text=_("Used for pages that have no meta description of their own."),
    )
    default_share_image = models.ForeignKey(
        get_image_model_string(),
        verbose_name=_("default share image"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text=_(
            "Shown when a page is shared on social media and has no image of its "
            "own. Shared cards are cropped to 1200 × 630 around the focal point."
        ),
    )
    twitter_site = models.CharField(
        _("X (Twitter) username"),
        max_length=16,
        blank=True,
        validators=[validators.validate_twitter_handle],
        help_text=_("Such as @example. Used for twitter:site."),
    )
    google_site_verification = models.CharField(
        _("Google Search Console"),
        max_length=100,
        blank=True,
        validators=[validators.validate_verification_token],
        help_text=_("The content of the google-site-verification meta tag."),
    )
    bing_site_verification = models.CharField(
        _("Bing Webmaster Tools"),
        max_length=100,
        blank=True,
        validators=[validators.validate_verification_token],
        help_text=_("The content of the msvalidate.01 meta tag."),
    )
    facebook_domain_verification = models.CharField(
        _("Facebook domain verification"),
        max_length=100,
        blank=True,
        validators=[validators.validate_verification_token],
        help_text=_("The content of the facebook-domain-verification meta tag."),
    )

    panels = [
        MultiFieldPanel(
            [FieldPanel("title_template"), FieldPanel("home_title_template")],
            heading=_("Page titles"),
        ),
        MultiFieldPanel(
            [
                FieldPanel(
                    "default_description",
                    widget=CharacterCountTextarea(recommended=160),
                ),
                FieldPanel("default_share_image"),
                FieldPanel("twitter_site"),
            ],
            heading=_("Defaults for search and social"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("google_site_verification"),
                FieldPanel("bing_site_verification"),
                FieldPanel("facebook_domain_verification"),
            ],
            heading=_("Site verification"),
        ),
    ]

    class Meta:
        verbose_name = _("search & social")
        verbose_name_plural = _("search & social")

    def clean(self):
        super().clean()
        self.twitter_site = validators.normalize_twitter_handle(self.twitter_site)


LOCAL_BUSINESS_TYPES = (
    "LocalBusiness",
    "ProfessionalService",
    "Store",
    "Restaurant",
    "CafeOrCoffeeShop",
    "LegalService",
    "AccountingService",
    "FinancialService",
    "RealEstateAgent",
    "HomeAndConstructionBusiness",
    "HealthAndBeautyBusiness",
    "MedicalBusiness",
    "Dentist",
    "LodgingBusiness",
    "Hotel",
    "TravelAgency",
    "AutomotiveBusiness",
    "EntertainmentBusiness",
    "SportsActivityLocation",
    "ChildCare",
    "EmploymentAgency",
)

ORGANIZATION_TYPE_CHOICES = [
    (
        _("Organization"),
        [
            ("Organization", _("Organization")),
            ("Corporation", _("Corporation")),
            ("NGO", _("Non-governmental organization (NGO)")),
            ("EducationalOrganization", _("Educational organization")),
            ("GovernmentOrganization", _("Government organization")),
            ("MedicalOrganization", _("Medical organization")),
            ("NewsMediaOrganization", _("News media organization")),
            ("PerformingGroup", _("Performing group")),
            ("SportsOrganization", _("Sports organization")),
        ],
    ),
    (
        _("Local business (customers visit or are served at an address)"),
        [
            ("LocalBusiness", _("Local business")),
            ("ProfessionalService", _("Professional service")),
            ("Store", _("Store")),
            ("Restaurant", _("Restaurant")),
            ("CafeOrCoffeeShop", _("Café or coffee shop")),
            ("LegalService", _("Legal service")),
            ("AccountingService", _("Accounting service")),
            ("FinancialService", _("Financial service")),
            ("RealEstateAgent", _("Real estate agent")),
            ("HomeAndConstructionBusiness", _("Home and construction business")),
            ("HealthAndBeautyBusiness", _("Health and beauty business")),
            ("MedicalBusiness", _("Medical business")),
            ("Dentist", _("Dentist")),
            ("LodgingBusiness", _("Lodging business")),
            ("Hotel", _("Hotel")),
            ("TravelAgency", _("Travel agency")),
            ("AutomotiveBusiness", _("Automotive business")),
            ("EntertainmentBusiness", _("Entertainment business")),
            ("SportsActivityLocation", _("Sports activity location")),
            ("ChildCare", _("Child care")),
            ("EmploymentAgency", _("Employment agency")),
        ],
    ),
]


@register_setting(icon="group", order=MENU_ORDER + 1)
class OrganizationSettings(TrackedSiteSetting):
    schema_type = models.CharField(
        _("type"),
        max_length=64,
        choices=ORGANIZATION_TYPE_CHOICES,
        default="Organization",
        help_text=_(
            "The schema.org type search engines and AI assistants see. Pick the most "
            "specific one that fits."
        ),
    )
    name = models.CharField(
        _("name"),
        max_length=255,
        blank=True,
        help_text=_("The name people know you by. Defaults to the site name."),
    )
    legal_name = models.CharField(_("legal name"), max_length=255, blank=True)
    alternate_name = models.CharField(
        _("alternate name"),
        max_length=255,
        blank=True,
        help_text=_("Another name you are known by, such as an abbreviation."),
    )
    description = models.TextField(_("description"), blank=True)
    logo = models.ForeignKey(
        get_image_model_string(),
        verbose_name=_("logo"),
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
        help_text=_("At least 112 × 112 pixels, on a plain background."),
    )
    founding_date = models.DateField(_("founding date"), null=True, blank=True)
    email = models.EmailField(_("email"), blank=True)
    telephone = models.CharField(
        _("telephone"),
        max_length=32,
        blank=True,
        help_text=_(
            "International format with the country code, such as +12025550123."
        ),
    )
    street_address = models.CharField(_("street address"), max_length=255, blank=True)
    address_locality = models.CharField(
        _("city or locality"), max_length=255, blank=True
    )
    address_region = models.CharField(_("region or state"), max_length=255, blank=True)
    postal_code = models.CharField(_("postal code"), max_length=32, blank=True)
    address_country = models.CharField(
        _("country"),
        max_length=2,
        blank=True,
        help_text=_("Two-letter ISO 3166-1 code, such as BD or DE."),
    )
    latitude = models.DecimalField(
        _("latitude"),
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-90), MaxValueValidator(90)],
    )
    longitude = models.DecimalField(
        _("longitude"),
        max_digits=9,
        decimal_places=6,
        null=True,
        blank=True,
        validators=[MinValueValidator(-180), MaxValueValidator(180)],
    )
    opening_hours = StreamField(
        [("hours", OpeningHoursBlock())],
        verbose_name=_("opening hours"),
        blank=True,
    )
    price_range = models.CharField(
        _("price range"),
        max_length=100,
        blank=True,
        help_text=_("Such as $$ or 500–2000 BDT."),
    )
    same_as = models.TextField(
        _("profiles elsewhere"),
        blank=True,
        validators=[validators.validate_profile_urls],
        help_text=_(
            "Full URLs of your official profiles (social media, Wikipedia, business "
            "directories), one per line."
        ),
    )

    panels = [
        MultiFieldPanel(
            [
                FieldPanel("schema_type"),
                FieldPanel("name"),
                FieldPanel("legal_name"),
                FieldPanel("alternate_name"),
                FieldPanel("description"),
                FieldPanel("logo"),
                FieldPanel("founding_date"),
            ],
            heading=_("Identity"),
        ),
        MultiFieldPanel(
            [FieldPanel("email"), FieldPanel("telephone")],
            heading=_("Contact"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("street_address"),
                FieldPanel("address_locality"),
                FieldPanel("address_region"),
                FieldPanel("postal_code"),
                FieldPanel("address_country"),
            ],
            heading=_("Address"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("latitude"),
                FieldPanel("longitude"),
                FieldPanel("opening_hours"),
                FieldPanel("price_range"),
            ],
            heading=_("Local business"),
            help_text=_("Only published for local business types."),
        ),
        FieldPanel("same_as"),
    ]

    class Meta:
        verbose_name = _("organization")
        verbose_name_plural = _("organization")

    @property
    def is_local_business(self):
        return self.schema_type in LOCAL_BUSINESS_TYPES

    def clean(self):
        super().clean()
        errors = {}
        self.telephone = validators.normalize_telephone(self.telephone)
        if self.telephone:
            try:
                validators.validate_telephone(self.telephone)
            except ValidationError as error:
                errors["telephone"] = error
        self.address_country = self.address_country.strip().upper()
        if self.address_country:
            try:
                validators.validate_country_code(self.address_country)
            except ValidationError as error:
                errors["address_country"] = error
        if (self.latitude is None) != (self.longitude is None):
            errors["longitude" if self.longitude is None else "latitude"] = (
                ValidationError(
                    _("Enter both latitude and longitude, or neither."),
                    code="incomplete_geo",
                )
            )
        if errors:
            raise ValidationError(errors)


@register_setting(icon="globe", order=MENU_ORDER + 2)
class CrawlerSettings(TrackedSiteSetting):
    allow_ai_search = models.BooleanField(
        _("allow AI search and answer bots"),
        default=True,
        help_text=_(
            "Bots such as OAI-SearchBot, Claude-SearchBot and PerplexityBot, which "
            "fetch pages to answer questions and link to them. Blocking them keeps "
            "the site out of AI answers."
        ),
    )
    allow_ai_training = models.BooleanField(
        _("allow AI training bots"),
        default=False,
        help_text=_(
            "Bots such as GPTBot, ClaudeBot, Google-Extended and CCBot, which collect "
            "content to train AI models. Blocking them does not affect search."
        ),
    )
    publish_content_signals = models.BooleanField(
        _("publish content signals"),
        default=True,
        help_text=_(
            "Adds a Content-Signal line to robots.txt that states how the content "
            "may be used (contentsignals.org)."
        ),
    )
    content_signal_search = models.BooleanField(
        _("search"),
        default=True,
        help_text=_("Content may be used to build a search index and show links."),
    )
    content_signal_ai_input = models.BooleanField(
        _("AI input"),
        default=True,
        help_text=_(
            "Content may be given to AI models as input for answers (grounding, "
            "retrieval-augmented generation)."
        ),
    )
    content_signal_ai_train = models.BooleanField(
        _("AI training"),
        default=False,
        help_text=_("Content may be used to train or fine-tune AI models."),
    )
    extra_disallow = models.TextField(
        _("paths to keep crawlers out of"),
        blank=True,
        validators=[validators.validate_disallow_paths],
        help_text=_("One path per line, such as /thank-you/."),
    )
    llms_summary = models.TextField(
        _("summary"),
        blank=True,
        help_text=_(
            "One or two sentences on who you are and what you do. Opens /llms.txt, "
            "the guide AI assistants read."
        ),
    )
    llms_details = models.TextField(
        _("details"),
        blank=True,
        help_text=_(
            "Optional Markdown with key facts: services, areas served, how to get in "
            "touch."
        ),
    )

    panels = [
        MultiFieldPanel(
            [FieldPanel("allow_ai_search"), FieldPanel("allow_ai_training")],
            heading=_("AI crawlers"),
        ),
        MultiFieldPanel(
            [
                FieldPanel("publish_content_signals"),
                FieldPanel("content_signal_search"),
                FieldPanel("content_signal_ai_input"),
                FieldPanel("content_signal_ai_train"),
            ],
            heading=_("Content signals"),
        ),
        FieldPanel("extra_disallow"),
        MultiFieldPanel(
            [FieldPanel("llms_summary"), FieldPanel("llms_details")],
            heading=_("llms.txt"),
        ),
    ]

    class Meta:
        verbose_name = _("AI & crawlers")
        verbose_name_plural = _("AI & crawlers")

    @property
    def extra_disallow_paths(self):
        return validators.lines(self.extra_disallow)


class SiteStatus(models.TextChoices):
    STAGING = "staging", _("Staging: hidden from search engines, no analytics")
    LIVE = "live", _("Live")


@register_setting(icon="sliders", order=MENU_ORDER + 3)
class SiteStatusSettings(TrackedSiteSetting):
    status = models.CharField(
        _("status"),
        max_length=16,
        choices=SiteStatus.choices,
        default=SiteStatus.STAGING,
    )
    production_url = models.CharField(
        _("production URL"),
        max_length=255,
        blank=True,
        validators=[validators.validate_production_url],
        help_text=_(
            "The address of the public site, such as https://www.example.com. Used "
            "for canonical URLs, structured data and the sitemap. Required to go "
            "live."
        ),
    )
    indexnow_key = models.CharField(
        _("IndexNow key"),
        max_length=128,
        blank=True,
        help_text=_("Generated when the site goes live."),
    )

    # The status changes only through the go-live checklist, so the checks it runs
    # (including the host project's own) cannot be skipped.
    panels = [
        FieldPanel(
            "status",
            read_only=True,
            help_text=_("Change it on the go-live checklist."),
        ),
        FieldPanel("production_url"),
        FieldPanel("indexnow_key", read_only=True),
    ]

    class Meta:
        verbose_name = _("site status")
        verbose_name_plural = _("site status")

    @property
    def is_live(self):
        return self.status == SiteStatus.LIVE

    def clean(self):
        super().clean()
        self.production_url = validators.normalize_production_url(self.production_url)
        if self.is_live and not self.production_url:
            raise ValidationError(
                {
                    "production_url": ValidationError(
                        _("Set the production URL before going live."),
                        code="required_to_go_live",
                    )
                }
            )

    def save(self, *args, **kwargs):
        self.production_url = validators.normalize_production_url(self.production_url)
        if self.is_live and not self.indexnow_key:
            self.indexnow_key = secrets.token_hex(16)
        super().save(*args, **kwargs)

    def on_change(self, before, changed_fields):
        super().on_change(before, changed_fields)
        if "status" in changed_fields:
            send_on_commit(
                site_status_changed,
                sender=type(self),
                instance=self,
                site=self.site,
                old=before["status"],
                new=self._stored_values["status"],
            )
