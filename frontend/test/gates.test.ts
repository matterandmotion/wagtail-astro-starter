import { mkdtemp, mkdir, rm, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { dirname, join } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { checkAssets } from '../scripts/gates/check-assets.mjs';
import { checkBundle } from '../scripts/gates/check-bundle.mjs';
import { checkLinks } from '../scripts/gates/check-links.mjs';
import { checkRedirects } from '../scripts/gates/check-redirects.mjs';
import { checkSeo, VERIFICATION_METAS } from '../scripts/gates/check-seo.mjs';
import { effectiveHeaders } from '../scripts/gates/lib/headers.mjs';
import { findTags, scriptContents } from '../scripts/gates/lib/html.mjs';
import { verificationMetas } from '../src/lib/seo.ts';
import { fixtureGlobals } from './helpers.ts';

let root: string;
let assetsDir: string;
let factsDir: string;
let workerDir: string;

async function put(dir: string, path: string, content: string) {
  await mkdir(dirname(join(dir, path)), { recursive: true });
  await writeFile(join(dir, path), content);
}

function page({
  title = 'About | Example Co',
  robots = 'noindex, nofollow',
  canonical = 'https://www.example.com/about/',
  jsonld = '{"@context":"https://schema.org","@graph":[{"@type":"WebPage"}]}',
  body = '',
  head = '',
} = {}) {
  return `<!doctype html><html><head><title>${title}</title><meta name="description" content="d">
<link rel="canonical" href="${canonical}"><meta name="robots" content="${robots}">
<script type="application/ld+json">${jsonld}</script>${head}</head><body>${body}</body></html>`;
}

const STAGING_HEADERS = '/*\n  X-Robots-Tag: noindex, nofollow\n/_astro/*\n  Cache-Control: immutable\n';
const LIVE_HEADERS = '/*\n  X-Content-Type-Options: nosniff\n  X-Robots-Tag: noindex\nhttps://www.example.com/*\n  ! X-Robots-Tag\n';
const STAGING_ROBOTS = 'User-agent: *\nAllow: /\n';
const LIVE_ROBOTS = 'User-agent: *\nAllow: /\n\nSitemap: https://www.example.com/sitemap.xml\n';

beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), 'gates-'));
  workerDir = join(root, 'worker');
  assetsDir = join(workerDir, 'assets');
  factsDir = join(root, 'facts');
  await put(factsDir, 'globals.json', JSON.stringify({ status: 'staging', production_url: 'https://www.example.com' }));
  await put(factsDir, 'pages.json', JSON.stringify({ entries: [{ id: 'page:4', hash: 'f'.repeat(64), path: '/about/', type: 'pages.StandardPage' }] }));
  await put(assetsDir, '_headers', STAGING_HEADERS);
  await put(assetsDir, '_redirects', '/old/ /about/ 301\n');
  await put(assetsDir, '404.html', page({ title: 'Not found', robots: 'noindex' }));
});
afterEach(() => rm(root, { recursive: true, force: true }));

describe('html helpers', () => {
  it('ignore markup inside scripts and comments', () => {
    const html = '<!-- <a href="/x/"> --><script>const s = "<a href=\'/y/\'>"</script><a class=x href="/z/?q=1">z</a>';
    expect(findTags(html, 'a')).toEqual([{ class: 'x', href: '/z/?q=1' }]);
    expect(scriptContents('<script type="application/ld+json">{"a":1}</script>', 'application/ld+json')).toEqual(['{"a":1}']);
  });
});

describe('check:links', () => {
  it('accepts pages, files, redirects and runtime paths', async () => {
    await put(assetsDir, 'about/index.html', page({ body: '<a href="/">home</a><a href="/old/">old</a><a href="/media/x.pdf">pdf</a><form action="/api/forms/7/"></form><a href="https://example.org/">ext</a><a href="#top">top</a>' }));
    await put(assetsDir, 'index.html', page({ body: '<a href="/about/#team">about</a><a href="/robots.txt">robots</a><a href="/cdn-cgi/image/width=1/media/a.jpg">img</a>' }));
    await put(assetsDir, 'robots.txt', '');
    const result = await checkLinks({ assetsDir });
    expect(result.errors).toEqual([]);
  });

  it('reports links to pages that were not built', async () => {
    await put(assetsDir, 'index.html', page({ body: '<a href="/missing/">x</a><link rel="alternate" href="/feed.xml">' }));
    const result = await checkLinks({ assetsDir });
    expect(result.errors).toEqual([
      '/index.html: <a href="/missing/"> does not resolve to a page, file or redirect',
      '/index.html: <link href="/feed.xml"> does not resolve to a page, file or redirect',
    ]);
  });
});

describe('check:redirects', () => {
  it('accepts redirects from addresses no page answers', async () => {
    await put(assetsDir, 'about/index.html', page());
    await put(assetsDir, '_redirects', '/old/ /about/ 301\n/old%20page/ /about/ 301\n/promo/ http://partner.example.org/ 302\n');
    expect((await checkRedirects({ assetsDir })).errors).toEqual([]);
  });

  it('fails a redirect that would hide a built page or file, however it is encoded', async () => {
    await put(assetsDir, 'about/index.html', page());
    await put(assetsDir, 'über-uns/index.html', page());
    await put(assetsDir, 'robots.txt', '');
    await put(assetsDir, '404.html', page());
    await put(assetsDir, '_redirects', '/about/ /team/ 301\n/%C3%BCber-uns/ /about/ 301\n/robots.txt /about/ 302\n/about /x/ 301\n/404/ /x/ 301\n');
    const { errors } = await checkRedirects({ assetsDir });
    expect(errors).toEqual([
      '_redirects line 1 (/about/ /team/ 301): hides /about/index.html; a built page always wins over a redirect',
      '_redirects line 2 (/%C3%BCber-uns/ /about/ 301): hides /über-uns/index.html; a built page always wins over a redirect',
      '_redirects line 3 (/robots.txt /about/ 302): hides /robots.txt; a built page always wins over a redirect',
      '_redirects line 4 (/about /x/ 301): hides /about/index.html; a built page always wins over a redirect',
      '_redirects line 5 (/404/ /x/ 301): hides /404.html; a built page always wins over a redirect',
    ]);
  });

  it('accepts old index.html addresses, which Cloudflare does not serve pages at', async () => {
    await put(assetsDir, 'index.html', page());
    await put(assetsDir, 'about/index.html', page());
    await put(assetsDir, '_redirects', '/index.html / 301\n/about/index.html /about/ 301\n');
    expect((await checkRedirects({ assetsDir })).errors).toEqual([]);
  });

  it('only warns about a redirect hiding a file from public/, which the backend cannot know', async () => {
    const publicDir = join(root, 'public');
    await put(publicDir, 'favicon.svg', '<svg/>');
    await put(assetsDir, 'favicon.svg', '<svg/>');
    await put(assetsDir, '_redirects', '/favicon.svg /media/logo.svg 301\n');
    const result = await checkRedirects({ assetsDir, publicDir });
    expect(result.errors).toEqual([]);
    expect(result.notes).toContain(
      'warning: _redirects line 1 (/favicon.svg /media/logo.svg 301) hides /favicon.svg from public/; rename the file or delete the redirect in Wagtail',
    );
  });

  it('fails loops and malformed lines', async () => {
    await put(assetsDir, '_redirects', '/loop/ /loop 301\n/a page/ /b/ 301\n/x/ /y/ 200\n');
    const { errors } = await checkRedirects({ assetsDir });
    expect(errors).toEqual([
      '_redirects line 1 (/loop/ /loop 301): redirects to itself',
      '_redirects line 2 (/a page/ /b/ 301): not a "from to status" rule',
      '_redirects line 3 (/x/ /y/ 200): not a "from to status" rule',
    ]);
  });
});

describe('check:assets', () => {
  it('reports /_astro/ references to files that do not exist', async () => {
    await put(assetsDir, '_astro/app.abc.js', 'import "/_astro/chunk.def.js";');
    await put(assetsDir, 'index.html', page({ head: '<script type="module" src="/_astro/app.abc.js"></script>' }));
    const result = await checkAssets({ assetsDir });
    expect(result.errors).toEqual(['/_astro/app.abc.js references /_astro/chunk.def.js, which is not in the output']);
  });
});

describe('_headers evaluation', () => {
  const file = [
    '/*',
    '  X-Robots-Tag: noindex',
    '  X-Frame-Options: SAMEORIGIN',
    'https://www.example.com/*',
    '  ! X-Robots-Tag',
    '/_astro/*',
    '  Cache-Control: immutable',
    '/docs/:name/*',
    '  X-Frame-Options: DENY',
    '',
  ].join('\n');

  it('applies matching rules in order, detaching and joining values', () => {
    expect(Object.fromEntries(effectiveHeaders(file, 'https://staging.example.net/about/'))).toEqual({
      'x-robots-tag': 'noindex',
      'x-frame-options': 'SAMEORIGIN',
    });
    expect(effectiveHeaders(file, 'https://www.example.com/about/').has('x-robots-tag')).toBe(false);
    expect(effectiveHeaders(file, 'https://www.example.com/_astro/a.js').get('cache-control')).toBe('immutable');
    expect(effectiveHeaders(file, 'https://www.example.com/docs/guide/x/').get('x-frame-options')).toBe('SAMEORIGIN, DENY');
  });

  it('matches host rules on the exact host only', () => {
    expect(effectiveHeaders(file, 'https://example.com/').get('x-robots-tag')).toBe('noindex');
    expect(effectiveHeaders(file, 'https://www.example.com.evil.test/').get('x-robots-tag')).toBe('noindex');
  });
});

describe('check:seo', () => {
  beforeEach(() => put(assetsDir, 'robots.txt', STAGING_ROBOTS));

  async function goLive(productionUrl = 'https://www.example.com') {
    await put(factsDir, 'globals.json', JSON.stringify({ status: 'live', production_url: productionUrl }));
    await put(assetsDir, 'robots.txt', LIVE_ROBOTS);
  }

  it('passes a staging site where every page is noindex', async () => {
    await put(assetsDir, 'about/index.html', page());
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual([]);
  });

  it('fails a staging page that is indexable, loads trackers or lacks the header rule', async () => {
    await put(assetsDir, 'about/index.html', page({ robots: 'index, follow', head: '<script src="https://www.googletagmanager.com/gtag/js?id=G-X"></script>' }));
    await put(assetsDir, '_headers', '/_astro/*\n  Cache-Control: immutable\n');
    const { errors } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      '/about/index.html: staging page is not noindex',
      '/about/index.html: staging page loads a tracker (googletagmanager.com)',
      '_headers: staging needs "X-Robots-Tag: noindex" on every host',
    ]);
  });

  it('fails a staging page that renders the tracking component or a configured tracker id', async () => {
    await put(
      factsDir,
      'globals.json',
      JSON.stringify({ status: 'staging', production_url: 'https://www.example.com', tracking: { ga4: 'G-ABC123', gtm: 'GTM-XYZ9', meta_pixel: '1234567890' } }),
    );
    await put(assetsDir, 'a/index.html', page({ head: '<script type="application/json" id="tracking-config">{}</script>' }));
    await put(assetsDir, 'b/index.html', page({ head: '<script type="module" src="/_astro/Tracking.astro_astro_type_script_index_0_lang.k_Oba8T-.js"></script>' }));
    await put(assetsDir, 'c/index.html', page({ head: '<script>window.dataLayer=[];gtag("config","G-ABC123")</script>' }));
    await put(assetsDir, 'd/index.html', page({ head: '<script>fbq("init", "1234567890")</script>' }));
    // The pixel id's digits outside a script are not a tracker (a phone number, say).
    await put(assetsDir, 'e/index.html', page({ body: '<p>Call 1234567890</p>' }));
    const { errors } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      '/a/index.html: staging page loads a tracker (the tracking component)',
      '/b/index.html: staging page loads a tracker (the tracking component)',
      '/c/index.html: staging page loads a tracker (G-ABC123)',
      '/d/index.html: staging page loads a tracker (Meta Pixel 1234567890)',
    ]);
  });

  it('fails a staging page with any verification meta the site can render', async () => {
    const [google, bing, facebook] = VERIFICATION_METAS;
    await put(assetsDir, 'a/index.html', page({ head: `<meta name="${google}" content="t">` }));
    await put(assetsDir, 'b/index.html', page({ head: `<meta name="${bing}" content="t"><meta name="${facebook}" content="t">` }));
    const { errors } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      '/a/index.html: staging page has a verification meta (google-site-verification)',
      '/b/index.html: staging page has a verification meta (msvalidate.01, facebook-domain-verification)',
    ]);
  });

  it('knows every verification meta the site renders', () => {
    const live = fixtureGlobals((globals) => {
      globals.site.status = 'live';
      globals.seo.verification = { google: 'g', bing: 'b', facebook: 'f' };
    });
    expect(verificationMetas(live).map((meta) => meta.name)).toEqual(VERIFICATION_METAS);
  });

  it('fails a staging site that advertises its sitemap or has an IndexNow key', async () => {
    await put(
      factsDir,
      'globals.json',
      JSON.stringify({ status: 'staging', production_url: 'https://www.example.com', indexnow_key: 'a1b2c3d4e5f6a7b8' }),
    );
    await put(assetsDir, 'robots.txt', 'User-agent: *\nAllow: /\n\nsitemap: https://www.example.com/sitemap.xml\n');
    await put(assetsDir, 'a1b2c3d4e5f6a7b8.txt', 'a1b2c3d4e5f6a7b8');
    // A key file added by hand, under a key the CMS does not know.
    await put(assetsDir, '0123456789abcdef.txt', '0123456789abcdef\n');
    // Text files that are not key files.
    await put(assetsDir, 'llms.txt', '# Example Co\n');
    await put(assetsDir, 'release-notes.txt', 'v1\n');
    await put(assetsDir, 'docs/fedcba9876543210.txt', 'fedcba9876543210');
    const { errors } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      'robots.txt: staging must not have a "Sitemap:" line',
      'the globals carry an IndexNow key in staging',
      '/0123456789abcdef.txt: staging serves an IndexNow key file',
      '/a1b2c3d4e5f6a7b8.txt: staging serves an IndexNow key file',
    ]);
  });

  it('fails a site without robots.txt', async () => {
    await rm(join(assetsDir, 'robots.txt'));
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual(['robots.txt is missing']);
  });

  it('fails a live site where every page is noindex or the noindex header remains', async () => {
    await goLive();
    await put(assetsDir, 'about/index.html', page());
    const { errors, notes } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      'the site is live but every page is noindex',
      '_headers: the production host www.example.com gets "X-Robots-Tag: noindex"',
    ]);
    expect(notes).toContain('noindex: /about/index.html');
  });

  it('passes a live site with indexable pages, noindex only off the production host', async () => {
    await goLive();
    await put(assetsDir, '_headers', LIVE_HEADERS);
    await put(assetsDir, 'about/index.html', page({ robots: 'index, follow' }));
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual([]);
  });

  it('fails a live site whose robots.txt does not advertise the sitemap', async () => {
    await goLive();
    await put(assetsDir, '_headers', LIVE_HEADERS);
    await put(assetsDir, 'about/index.html', page({ robots: 'index, follow' }));
    await put(assetsDir, 'robots.txt', STAGING_ROBOTS);
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual(['robots.txt: a live site needs its "Sitemap:" line']);
  });

  it('fails a live site whose other hosts are indexable', async () => {
    await goLive();
    await put(assetsDir, '_headers', '/*\n  X-Content-Type-Options: nosniff\n');
    await put(assetsDir, 'about/index.html', page({ robots: 'index, follow' }));
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual([
      '_headers: hosts other than www.example.com need "X-Robots-Tag: noindex"',
    ]);
  });

  it('accepts a live site whose production URL cannot have a host rule', async () => {
    await goLive('https://www.example.com:8443');
    await put(assetsDir, '_headers', '/*\n  X-Content-Type-Options: nosniff\n');
    await put(assetsDir, 'about/index.html', page({ robots: 'index, follow' }));
    expect((await checkSeo({ assetsDir, factsDir })).errors).toEqual([]);
  });

  it('requires one title, description, canonical and parseable JSON-LD per page', async () => {
    await put(assetsDir, 'a/index.html', page({ title: '' }));
    await put(assetsDir, 'b/index.html', page({ canonical: '/b/' }));
    await put(assetsDir, 'c/index.html', page({ jsonld: '{"@graph": [' }));
    await put(assetsDir, 'd/index.html', page().replace('<meta name="description" content="d">', ''));
    const { errors } = await checkSeo({ assetsDir, factsDir });
    expect(errors).toEqual([
      '/a/index.html: expected one non-empty <title>, found 1',
      '/b/index.html: canonical is not an absolute URL: /b/',
      expect.stringMatching(/^\/c\/index.html: JSON-LD does not parse/),
      '/d/index.html: expected one description meta, found 0',
    ]);
  });

  it('fails without a record of the content sync', async () => {
    await rm(join(factsDir, 'globals.json'));
    await expect(checkSeo({ assetsDir, factsDir })).rejects.toThrow(/No record of the last content sync/);
  });
});

describe('check:bundle', () => {
  it('passes an assets-only build', async () => {
    expect(await checkBundle({ workerDir, factsDir })).toMatchObject({ errors: [], notes: ['assets-only build: no Worker code'] });
  });

  it('fails when the Worker embeds content data or exceeds the budget', async () => {
    await put(workerDir, 'index.js', `export const store = {"hash":"${'f'.repeat(64)}"};`);
    const leaked = await checkBundle({ workerDir, factsDir });
    expect(leaked.errors).toEqual(['/index.js contains content data (1 entry hashes): an on-demand route imports the content store']);
    await put(workerDir, 'index.js', 'export default {};');
    const big = await checkBundle({ workerDir, factsDir, limitBytes: 10 });
    expect(big.errors[0]).toMatch(/over the 0 KiB budget/);
  });
});
