/** What Tracking.astro configured for this page; null when no tracker may load. */
export interface TrackingConfig {
  ga4: string | null;
  gtm: string | null;
  metaPixel: string | null;
  consent: boolean;
}

export function readTrackingConfig(): TrackingConfig | null {
  const element = document.getElementById('tracking-config');
  return element?.textContent ? (JSON.parse(element.textContent) as TrackingConfig) : null;
}
