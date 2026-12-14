// Bodies of the site-wide files that are rendered on every build:
// _redirects, _headers, sitemaps and llms.txt.
import type { Entry, Globals, Redirects } from './cms/schemas.ts';
import { absoluteUrl, indexableHost, STAGING_ROBOTS } from './seo.ts';

/** Cloudflare Workers static assets accept at most 2,000 static redirects. */
export const MAX_REDIRECTS = 2000;
/** The sitemap protocol allows 50,000 URLs per file; stay well below it. */
export const SITEMAP_CHUNK_SIZE = 45_000;

export function redirectsFile(redirects: Redirects): string {
  if (redirects.items.length > MAX_REDIRECTS) {
    throw new Error(
      `The CMS has ${redirects.items.length} redirects; Cloudflare static assets allow at most ${MAX_REDIRECTS}. ` +
        'Remove old redirects in Wagtail before building.',
    );
  }
  return redirects.items.map(({ from, to, status }) => `${from} ${to} ${status}\n`).join('');
}

/**
 * _headers for the static files (Worker responses set their own). Everything
 * is noindex except on the indexable host: rules apply in file order, and
 * `! X-Robots-Tag` in the host rule removes what `/*` added. Host rules must
 * be https without a port; a live site whose production URL is not gets no
 * X-Robots-Tag at all rather than a noindex on its real host.
 */
export function headersFile(globals: Globals): string {
  const site = [
    'X-Content-Type-Options: nosniff',
    'Referrer-Policy: strict-origin-when-cross-origin',
    'X-Frame-Options: SAMEORIGIN',
    'Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=()',
    'Strict-Transport-Security: max-age=31536000',
  ];
  const host = indexableHost(globals);
  const production = new URL(globals.site.production_url);
  const hostRule = host !== null && production.protocol === 'https:' && production.port === '';
  if (host === null || hostRule) site.push(`X-Robots-Tag: ${STAGING_ROBOTS}`);
  const rules: [string, string[]][] = [['/*', site]];
  if (hostRule) rules.push([`https://${host}/*`, ['! X-Robots-Tag']]);
  // Hashed file names: safe to cache forever. Setting it here also stops the
  // adapter from appending its own (duplicate) rule.
  rules.push(['/_astro/*', ['Cache-Control: public, max-age=31536000, immutable']]);
  return rules.map(([pattern, headers]) => `${pattern}\n${headers.map((h) => `  ${h}\n`).join('')}`).join('');
}

/** Pages listed in sitemaps. The backend already excludes noindex pages; checked again here. */
export function sitemapPages(pages: readonly Entry[]): Entry[] {
  return pages.filter((page) => page.seo.sitemap.include && page.seo.robots.index).sort(byPath);
}

export function sitemapChunkCount(pages: readonly Entry[]): number {
  return Math.max(1, Math.ceil(sitemapPages(pages).length / SITEMAP_CHUNK_SIZE));
}

export function sitemapIndex(globals: Globals, chunkCount: number): string {
  const maps = Array.from({ length: chunkCount }, (_, i) => `  <sitemap><loc>${xml(absoluteUrl(globals, sitemapPath(i + 1)))}</loc></sitemap>`);
  return xmlDocument(`<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${maps.join('\n')}\n</sitemapindex>`);
}

export function sitemapPath(chunk: number): string {
  return `/sitemap-${chunk}.xml`;
}

export function sitemapChunk(globals: Globals, pages: readonly Entry[], chunk: number): string {
  const slice = sitemapPages(pages).slice((chunk - 1) * SITEMAP_CHUNK_SIZE, chunk * SITEMAP_CHUNK_SIZE);
  const urls = slice.map((page) => {
    const lines = [`    <loc>${xml(absoluteUrl(globals, page.path))}</loc>`];
    if (page.seo.sitemap.lastmod) lines.push(`    <lastmod>${xml(page.seo.sitemap.lastmod)}</lastmod>`);
    for (const image of page.seo.sitemap.images) {
      lines.push(`    <image:image><image:loc>${xml(absoluteUrl(globals, image))}</image:loc></image:image>`);
    }
    return `  <url>\n${lines.join('\n')}\n  </url>`;
  });
  return xmlDocument(
    '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" ' +
      `xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">\n${urls.join('\n')}\n</urlset>`,
  );
}

/** llms.txt (https://llmstxt.org): the site summary and the pages that opted in. */
export function llmsTxt(globals: Globals, pages: readonly Entry[]): string {
  const { summary, details } = globals.seo.llms;
  const lines = [`# ${globals.site.name}`, ''];
  if (summary.trim()) lines.push(`> ${summary.trim().replace(/\s*\n\s*/g, ' ')}`, '');
  if (details.trim()) lines.push(details.trim(), '');
  const listed = pages.filter((page) => page.seo.llms.include && page.seo.robots.index).sort(byPath);
  if (listed.length > 0) {
    lines.push('## Pages', '');
    for (const page of listed) {
      const description = page.seo.description.trim().replace(/\s*\n\s*/g, ' ');
      lines.push(`- [${markdownText(page.title)}](${absoluteUrl(globals, page.path)})${description ? `: ${description}` : ''}`);
    }
    lines.push('');
  }
  return lines.join('\n');
}

/** Code-point order, so the output never depends on the build machine's locale. */
function byPath(a: Entry, b: Entry): number {
  return a.path < b.path ? -1 : a.path > b.path ? 1 : 0;
}

function xmlDocument(body: string): string {
  return `<?xml version="1.0" encoding="UTF-8"?>\n${body}\n`;
}

function xml(value: string): string {
  return value.replace(/[<>&'"]/g, (char) => `&${{ '<': 'lt', '>': 'gt', '&': 'amp', "'": 'apos', '"': 'quot' }[char]};`);
}

function markdownText(value: string): string {
  return value.replace(/[[\]]/g, '\\$&');
}
