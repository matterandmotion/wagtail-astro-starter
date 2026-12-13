import { describe, expect, it } from 'vitest';
import {
  headersFile,
  llmsTxt,
  MAX_REDIRECTS,
  redirectsFile,
  SITEMAP_CHUNK_SIZE,
  sitemapChunk,
  sitemapChunkCount,
  sitemapIndex,
} from '../src/lib/outputs.ts';
import { effectiveHeaders } from '../scripts/gates/lib/headers.mjs';
import { fixtureEntries, fixtureGlobals, fixtureRedirects } from './helpers.ts';

const live = () => fixtureGlobals((globals) => (globals.site.status = 'live'));

describe('_redirects', () => {
  it('writes one "from to status" line per redirect', () => {
    expect(redirectsFile(fixtureRedirects())).toBe('/old-about/ /about/ 301\n/promo/ https://partner.example.org/ 302\n');
  });

  it(`fails with more than ${MAX_REDIRECTS} redirects`, () => {
    const items = Array.from({ length: MAX_REDIRECTS + 1 }, (_, i) => ({ from: `/old-${i}/`, to: '/', status: 301 as const }));
    expect(() => redirectsFile({ ...fixtureRedirects(), items })).toThrow(/2001 redirects.*at most 2000/);
    expect(() => redirectsFile({ ...fixtureRedirects(), items: items.slice(1) })).not.toThrow();
  });
});

describe('_headers', () => {
  const robotsAt = (file: string, url: string) => effectiveHeaders(file, url).get('x-robots-tag');

  it('noindexes every host in staging', () => {
    const file = headersFile(fixtureGlobals());
    expect(file).toMatch(/^\/\*\n(?: {2}.+\n)*? {2}X-Robots-Tag: noindex, nofollow\n/);
    expect(robotsAt(file, 'https://www.example.com/')).toBe('noindex, nofollow');
    expect(robotsAt(file, 'https://staging.example.net/about/')).toBe('noindex, nofollow');
  });

  it('noindexes every host but the production host of a live site', () => {
    const file = headersFile(live());
    expect(file).toContain('https://www.example.com/*\n  ! X-Robots-Tag\n');
    expect(robotsAt(file, 'https://www.example.com/about/')).toBeUndefined();
    expect(robotsAt(file, 'https://example.com/about/')).toBe('noindex, nofollow');
    expect(robotsAt(file, 'https://site.example.workers.dev/')).toBe('noindex, nofollow');
  });

  it('leaves a live site indexable when its production URL cannot be a host rule', () => {
    const file = headersFile(fixtureGlobals((globals) => {
      globals.site.status = 'live';
      globals.site.production_url = 'http://www.example.com';
    }));
    expect(file).not.toContain('X-Robots-Tag');
  });

  it('caches hashed assets forever and sends security headers', () => {
    const headers = headersFile(live());
    expect(headers).toContain('/_astro/*\n  Cache-Control: public, max-age=31536000, immutable\n');
    expect(headers).toContain('X-Content-Type-Options: nosniff');
    expect(headers).toContain('Strict-Transport-Security: max-age=31536000');
  });
});

describe('sitemaps', () => {
  const globals = live();
  const pages = fixtureEntries();

  it('lists absolute URLs with lastmod and images, without noindex pages', () => {
    const xml = sitemapChunk(globals, pages, 1);
    expect(xml).toContain('<loc>https://www.example.com/about/</loc>');
    expect(xml).toContain('<lastmod>2026-12-10T12:30:00Z</lastmod>');
    expect(xml).toContain('<image:loc>https://www.example.com/media/original_images/team.jpg</image:loc>');
    expect(xml).not.toContain('/journal/older-note/');
  });

  it('excludes noindex pages even if the backend included them', () => {
    const page = structuredClone(pages.find((entry) => entry.id === 'page:4')!);
    page.seo.robots.index = false;
    page.seo.sitemap.include = true;
    expect(sitemapChunk(globals, [page], 1)).not.toContain('/about/');
  });

  it(`splits into chunks of ${SITEMAP_CHUNK_SIZE} URLs`, () => {
    const base = pages.find((entry) => entry.id === 'page:4')!;
    const many = Array.from({ length: SITEMAP_CHUNK_SIZE + 1 }, (_, i) => ({ ...base, path: `/p/${String(i).padStart(6, '0')}/` }));
    expect(sitemapChunkCount(many)).toBe(2);
    expect(sitemapChunk(globals, many, 2).match(/<url>/g)).toHaveLength(1);
    expect(sitemapIndex(globals, 2)).toContain('<loc>https://www.example.com/sitemap-2.xml</loc>');
  });
});

describe('llms.txt', () => {
  it('lists the site summary and the pages that opted in', () => {
    const text = llmsTxt(live(), fixtureEntries());
    expect(text.startsWith('# Example Co\n\n> Example Co is a design studio.\n')).toBe(true);
    expect(text).toContain('- [About us](https://www.example.com/about/): Who we are and how we work.');
    expect(text).not.toContain('older-note');
  });
});
