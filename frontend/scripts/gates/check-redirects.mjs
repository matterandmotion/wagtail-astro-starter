// @ts-check
// Cloudflare applies a _redirects rule before it serves a file; Wagtail
// redirects only when no page answers. A rule whose source is a built page or
// file would hide it, and a rule that points at its own source loops. The
// backend leaves both out (headless/serializers/redirects.py: page paths and
// the files the site builds from the CMS); this gate fails the build if one
// gets through anyway, and checks every line is a well-formed rule.
//
// Two kinds of source are fine. `/about/index.html`: Cloudflare serves the
// page at `/about/` and only redirects its file name there, so an old
// address may redirect instead. A file from `public/`: the backend cannot
// know the site's own files, so a redirect hiding one is reported as a
// warning (rename the file or delete the redirect) rather than blocking
// every build of the site.
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { isMain, listSiteFiles, runGateCli } from './lib/html.mjs';
import { ASSETS_DIR, ROOT } from '../lib/paths.mjs';

const STATUSES = new Set(['301', '302', '303', '307', '308']);

function safeDecode(/** @type {string} */ path) {
  try {
    return decodeURI(path);
  } catch {
    return path;
  }
}

/** The path a request matches, whatever its encoding or trailing slash. */
function comparable(/** @type {string} */ path) {
  return safeDecode(path).replace(/\/+$/, '') || '/';
}

/** The paths a redirect would hide: a page's `/a/` (and `/a`), not its file name `/a/index.html`. */
function servedPaths(/** @type {string} */ file) {
  if (file.endsWith('/index.html')) return [file.slice(0, -'index.html'.length)];
  if (file.endsWith('.html')) return [file, file.slice(0, -'.html'.length)];
  return [file];
}

async function listPublicFiles(/** @type {string} */ publicDir) {
  try {
    return new Set(await listSiteFiles(publicDir));
  } catch {
    return new Set();
  }
}

export async function checkRedirects({ assetsDir = ASSETS_DIR, publicDir = join(ROOT, 'public') } = {}) {
  const files = await listSiteFiles(assetsDir);
  if (!files.includes('/_redirects')) return { name: 'check:redirects', errors: [], notes: ['no _redirects file'] };

  /** @type {Map<string, string>} comparable path → the file that answers it */
  const served = new Map();
  for (const file of files) {
    if (file === '/_redirects' || file === '/_headers') continue;
    for (const path of servedPaths(file)) served.set(comparable(path), file);
  }
  const publicFiles = await listPublicFiles(publicDir);

  const errors = [];
  const warnings = [];
  const lines = (await readFile(join(assetsDir, '_redirects'), 'utf8')).split('\n');
  let rules = 0;
  for (const [index, raw] of lines.entries()) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    rules++;
    const where = `_redirects line ${index + 1} (${line})`;
    const [from = '', to = '', status = '', ...rest] = line.split(/\s+/);
    if (rest.length > 0 || !from.startsWith('/') || !to || !STATUSES.has(status)) {
      errors.push(`${where}: not a "from to status" rule`);
      continue;
    }
    const file = served.get(comparable(from));
    if (file && publicFiles.has(file)) {
      warnings.push(`warning: ${where} hides ${file} from public/; rename the file or delete the redirect in Wagtail`);
    } else if (file) errors.push(`${where}: hides ${file}; a built page always wins over a redirect`);
    else if (to.startsWith('/') && comparable(to) === comparable(from)) errors.push(`${where}: redirects to itself`);
  }
  return { name: 'check:redirects', errors, notes: [`${rules} redirects checked against ${served.size} served paths`, ...warnings] };
}

if (isMain(import.meta.url)) await runGateCli(() => checkRedirects());
