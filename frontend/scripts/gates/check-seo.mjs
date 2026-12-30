// @ts-check
// Head metadata and indexing rules. The site status comes from the content
// sync record, never from the output being checked.
//   staging: every page noindex, X-Robots-Tag noindex on every host, no trackers
//            (no tracker hosts, tracking config or module, or configured ids),
//            no verification metas, no Sitemap: line in robots.txt, no IndexNow
//            key in the globals and no key file in the output
//   live:    not every page noindex, no X-Robots-Tag noindex on the production
//            host, noindex on every other host (aliases, preview hosts), a
//            Sitemap: line in robots.txt
//   always:  exactly one title, description, canonical (absolute) and robots
//            meta per page, one JSON-LD script with a parseable @graph, and a
//            robots.txt
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { readGlobalsFacts } from './lib/facts.mjs';
import { effectiveHeaders } from './lib/headers.mjs';
import { findTags, isMain, listSiteFiles, runGateCli, scriptContents, titles } from './lib/html.mjs';
import { ASSETS_DIR, SYNC_FACTS_DIR } from '../lib/paths.mjs';

const TRACKER_HOSTS = ['googletagmanager.com', 'connect.facebook.net', 'facebook.com/tr'];
/** What src/components/Tracking.astro renders: its config script and its module. */
const TRACKING_MARKERS = ['id="tracking-config"', 'Tracking.astro_astro_type_script'];
/** The metas verificationMetas() in src/lib/seo.ts renders (a test keeps them equal). */
export const VERIFICATION_METAS = ['google-site-verification', 'msvalidate.01', 'facebook-domain-verification'];
/** A top-level file IndexNow could read as a key file: /{key}.txt, in the key format the schema enforces. */
const KEY_FILE = /^\/([A-Za-z0-9-]{8,128})\.txt$/;
/** Field names in robots.txt are case-insensitive. */
const SITEMAP_LINE = /^[ \t]*sitemap[ \t]*:/im;

/** Every inline script's text, whatever its type. */
function allScripts(/** @type {string} */ html) {
  return [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script\s*>/gi)].map((match) => match[1] ?? '').join('\n');
}

/**
 * Why a staging page counts as tracking visitors, or null. The tracker ids
 * configured in the CMS (from the sync record) are found even where the
 * hosts are not, such as in a tracking script added by hand.
 * @param {string} html
 * @param {{ ga4?: string | null, gtm?: string | null, meta_pixel?: string | null }} tracking
 */
function trackerIn(html, tracking) {
  const host = TRACKER_HOSTS.find((candidate) => html.includes(candidate));
  if (host) return host;
  if (TRACKING_MARKERS.some((marker) => html.includes(marker))) return 'the tracking component';
  for (const id of [tracking.ga4, tracking.gtm]) if (id && html.includes(id)) return id;
  // Digits alone could appear anywhere in a page; only scripts count.
  const pixel = tracking.meta_pixel;
  if (pixel && new RegExp(`\\b${pixel}\\b`).test(allScripts(html))) return `Meta Pixel ${pixel}`;
  return null;
}

/**
 * IndexNow key files in the output: the file named after the key in the sync
 * record, and any other /{name}.txt that holds just its own name, which is
 * how IndexNow verifies a key (a file added to public/ by hand, say).
 * @param {string} assetsDir
 * @param {string[]} files
 * @param {string | null} key
 */
async function indexNowKeyFiles(assetsDir, files, key) {
  const found = [];
  for (const file of files) {
    const name = KEY_FILE.exec(file)?.[1];
    if (name && (name === key || (await readFile(join(assetsDir, file), 'utf8')).trim() === name)) found.push(file);
  }
  return found;
}

/** Stands for every host that is not the production host. */
const OTHER_HOST = 'https://other-host.invalid/';

/** @param {{ assetsDir?: string, factsDir?: string }} [options] */
export async function checkSeo({ assetsDir = ASSETS_DIR, factsDir = SYNC_FACTS_DIR } = {}) {
  const {
    status,
    production_url: productionUrl,
    tracking = {},
    indexnow_key: indexNowKey = null,
  } = await readGlobalsFacts(factsDir);
  const staging = status === 'staging';
  const files = await listSiteFiles(assetsDir);
  const pages = files.filter((file) => file.endsWith('.html'));
  const errors = [];
  const noindexPages = [];
  let indexable = 0;

  for (const page of pages) {
    const html = await readFile(join(assetsDir, page), 'utf8');
    const metas = findTags(html, 'meta');
    const named = (/** @type {string} */ name) => metas.filter((meta) => meta.name?.toLowerCase() === name);
    const fail = (/** @type {string} */ message) => errors.push(`${page}: ${message}`);

    const title = titles(html);
    if (title.count !== 1 || !title.text) fail(`expected one non-empty <title>, found ${title.count}`);
    const robots = named('robots');
    if (robots.length !== 1) fail(`expected one robots meta, found ${robots.length}`);
    const noindex = robots.some((meta) => /\bnoindex\b/i.test(meta.content ?? ''));

    if (page === '/404.html') {
      if (!noindex) fail('the 404 page must be noindex');
      continue;
    }
    if (!noindex) indexable++;
    else if (!staging) noindexPages.push(page);
    if (staging && !noindex) fail('staging page is not noindex');

    if (named('description').length !== 1) fail(`expected one description meta, found ${named('description').length}`);
    const canonicals = findTags(html, 'link').filter((link) => link.rel?.toLowerCase() === 'canonical');
    if (canonicals.length !== 1) fail(`expected one canonical link, found ${canonicals.length}`);
    else if (!/^https?:\/\//.test(canonicals[0]?.href ?? '')) fail(`canonical is not an absolute URL: ${canonicals[0]?.href}`);

    const jsonLd = scriptContents(html, 'application/ld+json');
    if (jsonLd.length !== 1) fail(`expected one JSON-LD script, found ${jsonLd.length}`);
    for (const source of jsonLd) {
      try {
        const graph = JSON.parse(source)['@graph'];
        if (!Array.isArray(graph) || graph.length === 0) fail('JSON-LD has no @graph');
      } catch (error) {
        fail(`JSON-LD does not parse: ${error instanceof Error ? error.message : error}`);
      }
    }

    if (staging) {
      const tracker = trackerIn(html, tracking);
      if (tracker) fail(`staging page loads a tracker (${tracker})`);
      const verification = VERIFICATION_METAS.filter((name) => named(name).length > 0);
      if (verification.length > 0) fail(`staging page has a verification meta (${verification.join(', ')})`);
    }
  }

  const notes = [`${pages.length} pages, site status ${status}, ${indexable} indexable`];
  // Single noindex pages are legitimate on a live site; only "all noindex" is a mistake.
  if (noindexPages.length > 0) notes.push(`noindex: ${noindexPages.join(', ')}`);
  if (!staging && indexable === 0) errors.push('the site is live but every page is noindex');

  const headers = files.includes('/_headers') ? await readFile(join(assetsDir, '_headers'), 'utf8') : '';
  const noindexAt = (/** @type {string} */ url) => /\bnoindex\b/i.test(effectiveHeaders(headers, url).get('x-robots-tag') ?? '');
  const production = new URL('/', productionUrl);
  if (staging) {
    if (!noindexAt(production.href) || !noindexAt(OTHER_HOST)) {
      errors.push('_headers: staging needs "X-Robots-Tag: noindex" on every host');
    }
  } else {
    if (noindexAt(production.href)) errors.push(`_headers: the production host ${production.host} gets "X-Robots-Tag: noindex"`);
    // Host rules need https without a port; src/lib/outputs.ts leaves other production URLs without the rule.
    if (production.protocol === 'https:' && production.port === '' && !noindexAt(OTHER_HOST)) {
      errors.push(`_headers: hosts other than ${production.host} need "X-Robots-Tag: noindex"`);
    }
  }

  if (files.includes('/robots.txt')) {
    const sitemapLine = SITEMAP_LINE.test(await readFile(join(assetsDir, 'robots.txt'), 'utf8'));
    if (staging && sitemapLine) errors.push('robots.txt: staging must not have a "Sitemap:" line');
    if (!staging && !sitemapLine) errors.push('robots.txt: a live site needs its "Sitemap:" line');
  } else {
    errors.push('robots.txt is missing');
  }

  if (staging) {
    if (indexNowKey) errors.push('the globals carry an IndexNow key in staging');
    for (const file of await indexNowKeyFiles(assetsDir, files, indexNowKey)) {
      errors.push(`${file}: staging serves an IndexNow key file`);
    }
  }

  return { name: 'check:seo', errors, notes };
}

if (isMain(import.meta.url)) await runGateCli(() => checkSeo());
