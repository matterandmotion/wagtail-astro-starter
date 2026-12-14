// @ts-check
// Head metadata and indexing rules. The site status comes from the content
// sync record, never from the output being checked.
//   staging: every page noindex, X-Robots-Tag noindex on every host, no trackers
//            (no tracker hosts, tracking config or module, or configured ids)
//   live:    not every page noindex, no X-Robots-Tag noindex on the production
//            host, noindex on every other host (aliases, preview hosts)
//   always:  exactly one title, description, canonical (absolute) and robots
//            meta per page, and one JSON-LD script with a parseable @graph
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { readGlobalsFacts } from './lib/facts.mjs';
import { effectiveHeaders } from './lib/headers.mjs';
import { findTags, isMain, listSiteFiles, runGateCli, scriptContents, titles } from './lib/html.mjs';
import { ASSETS_DIR, SYNC_FACTS_DIR } from '../lib/paths.mjs';

const TRACKER_HOSTS = ['googletagmanager.com', 'connect.facebook.net', 'facebook.com/tr'];
/** What src/components/Tracking.astro renders: its config script and its module. */
const TRACKING_MARKERS = ['id="tracking-config"', 'Tracking.astro_astro_type_script'];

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
/** Stands for every host that is not the production host. */
const OTHER_HOST = 'https://other-host.invalid/';

/** @param {{ assetsDir?: string, factsDir?: string }} [options] */
export async function checkSeo({ assetsDir = ASSETS_DIR, factsDir = SYNC_FACTS_DIR } = {}) {
  const { status, production_url: productionUrl, tracking = {} } = await readGlobalsFacts(factsDir);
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
      if (named('google-site-verification').length > 0) fail('staging page has a verification meta');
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

  return { name: 'check:seo', errors, notes };
}

if (isMain(import.meta.url)) await runGateCli(() => checkSeo());
