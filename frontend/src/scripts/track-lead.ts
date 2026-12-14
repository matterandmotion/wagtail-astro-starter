// Conversion event for a successful form submission, sent to whichever
// trackers the site uses. A no-op in staging, previews or without trackers.
import { readTrackingConfig } from './tracking-config';

export function trackLead(formName: string): void {
  const config = readTrackingConfig();
  if (!config) return;
  if (config.ga4) window.gtag?.('event', 'generate_lead', { form_name: formName });
  // GTM decides what to send where; pushing to the dataLayer without GTM
  // would only risk double counting through gtag.js.
  if (config.gtm) window.dataLayer?.push({ event: 'generate_lead', form_name: formName });
  // fbq exists only once the Pixel has loaded (after consent, when required).
  if (config.metaPixel) window.fbq?.('track', 'Lead', { content_name: formName });
}
