"""Tell search engines which pages a successful deployment changed (IndexNow).

Each deployment records the paths of the entries that were added, changed or
removed before it was triggered (headless.snapshots). When a build succeeds,
the changes of that deployment and of every earlier one not yet announced
(skipped, failed or still pending builds, whose content this build also
contains) are submitted once. wagtail-headless-seo only submits for live
sites, so changes made in staging are dropped; going live records every path
instead (headless.signals).
"""

import logging

from django.db import transaction
from django.db.models import Q
from wagtail_headless_seo import indexnow

from .models import Deployment
from .paths import default_site

logger = logging.getLogger(__name__)


def _take_unannounced_paths(deployment: Deployment) -> list[str]:
    """Mark the changes this deployment's build published as announced and return their paths."""
    up_to_this_one = Q(pk=deployment.pk)
    if deployment.triggered_at is not None:
        up_to_this_one |= Q(triggered_at__lte=deployment.triggered_at)
    with transaction.atomic():
        rows = list(
            Deployment.objects.select_for_update()
            .filter(up_to_this_one, changes_announced=False)
            .values_list("pk", "changed_paths")
        )
        Deployment.objects.filter(pk__in=[pk for pk, _ in rows]).update(changes_announced=True)
    return sorted({path for _, paths in rows for path in paths})


def announce_changes(deployment: Deployment) -> None:
    """Submit the changed URLs after a successful build. Never raises.

    A notice that fails only means search engines find the change on their
    next visit, so errors are logged and the deployment sync carries on.
    """
    try:
        paths = _take_unannounced_paths(deployment)
        if not paths:
            return
        result = indexnow.submit(paths, site=default_site())
    except Exception:
        logger.exception("IndexNow announcement failed for deployment %s", deployment.pk)
        return
    if result.skipped:
        logger.info(
            "IndexNow: %d changed URL(s) of deployment %s not submitted (%s)",
            len(paths),
            deployment.pk,
            result.skipped,
        )
    elif not result.ok:
        logger.warning(
            "IndexNow: only %d of %d changed URL(s) of deployment %s were accepted",
            result.submitted,
            len(paths),
            deployment.pk,
        )
