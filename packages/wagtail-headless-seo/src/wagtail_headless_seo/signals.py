"""Signals for host projects.

Both are sent after the saving transaction commits, so receivers can safely enqueue
work (a rebuild, snapshot regeneration) that reads the new values.
"""

from django.dispatch import Signal

#: Sent when a saved settings object differs from what was stored before.
#: ``sender`` is the settings model; kwargs: ``instance``, ``site``,
#: ``changed_fields`` (sorted list of field names).
seo_settings_changed = Signal()

#: Sent when a site switches between staging and live.
#: ``sender`` is ``SiteStatusSettings``; kwargs: ``instance``, ``site``, ``old``,
#: ``new`` (``"staging"`` or ``"live"``).
site_status_changed = Signal()
