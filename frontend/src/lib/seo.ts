// SEO, staging and tracking rules. The backend resolves page SEO; the frontend
// renders it as given and applies the staging rules on top.
import type { Globals, PageSeo } from './cms/schemas.ts';

export const STAGING_ROBOTS = 'noindex, nofollow';

export function isStaging(globals: Globals): boolean {
  return globals.site.status === 'staging';
}

/**
 * The one host search engines may index: the production host of a live site.
 * None in staging; on a live site every other host that serves it (an alias,
 * a preview host) is noindex, so only the canonical host gets indexed.
 */
export function indexableHost(globals: Globals): string | null {
  return isStaging(globals) ? null : new URL(globals.site.production_url).host;
}

/** The robots meta value: always noindex in staging, else the page's own setting. */
export function robotsContent(globals: Globals, robots: PageSeo['robots']): string {
  if (isStaging(globals)) return STAGING_ROBOTS;
  return `${robots.index ? 'index' : 'noindex'}, ${robots.follow ? 'follow' : 'nofollow'}`;
}

type JsonLdNode = Record<string, unknown>;

/** Merges site and page nodes into one document with a single @graph. */
export function jsonLdGraph(...nodeLists: readonly (readonly JsonLdNode[])[]): JsonLdNode {
  const graph = nodeLists.flat().map((node) => {
    const { '@context': _context, ...rest } = node;
    return rest;
  });
  return { '@context': 'https://schema.org', '@graph': graph };
}

/**
 * JSON for an inline <script>: `<` (and `>`, `&`, U+2028/9) are escaped as
 * unicode sequences so content can never close the script element.
 */
export function serializeJsonLd(value: unknown): string {
  return JSON.stringify(value).replace(/[<>&\u2028\u2029]/g, (char) => `\\u${char.charCodeAt(0).toString(16).padStart(4, '0')}`);
}

/** Absolute URL on the production host (canonical, sitemap, llms.txt). */
export function absoluteUrl(globals: Globals, path: string): string {
  return new URL(path, globals.site.production_url).href;
}

export interface TrackingSetup {
  ga4: string | null;
  gtm: string | null;
  metaPixel: string | null;
  consent: Globals['tracking']['consent'];
}

/** Trackers to load, or null when none may load: staging, previews, or nothing configured. */
export function trackingSetup(globals: Globals, options: { preview?: boolean } = {}): TrackingSetup | null {
  if (isStaging(globals) || options.preview) return null;
  const { ga4, gtm, meta_pixel: metaPixel, consent } = globals.tracking;
  if (!ga4 && !gtm && !metaPixel) return null;
  return { ga4, gtm, metaPixel, consent };
}

/** Search engine verification metas; only for live sites. */
export function verificationMetas(globals: Globals): { name: string; content: string }[] {
  if (isStaging(globals)) return [];
  const { google, bing, facebook } = globals.seo.verification;
  return [
    google && { name: 'google-site-verification', content: google },
    bing && { name: 'msvalidate.01', content: bing },
    facebook && { name: 'facebook-domain-verification', content: facebook },
  ].filter((meta): meta is { name: string; content: string } => Boolean(meta));
}
