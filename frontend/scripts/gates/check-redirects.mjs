// @ts-check
// Cloudflare applies a _redirects rule before it serves a file; Wagtail
// redirects only when no page answers. A rule whose source is a built page
// would hide that page, and a rule that points at its own source loops. The
// backend leaves both out (headless/serializers/redirects.py); this gate
// fails the build if one gets through anyway, and checks every line is a
// well-formed `from to status` rule.
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { isMain, listSiteFiles, runGateCli } from './lib/html.mjs';
import { ASSETS_DIR } from '../lib/paths.mjs';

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

/** The paths a built file answers: `/a/index.html` answers `/a/` (and `/a`). */
function servedPaths(/** @type {string} */ file) {
  if (file.endsWith('/index.html')) return [file, file.slice(0, -'index.html'.length)];
  if (file.endsWith('.html')) return [file, file.slice(0, -'.html'.length)];
  return [file];
}

export async function checkRedirects({ assetsDir = ASSETS_DIR } = {}) {
  const files = await listSiteFiles(assetsDir);
  if (!files.includes('/_redirects')) return { name: 'check:redirects', errors: [], notes: ['no _redirects file'] };

  /** @type {Map<string, string>} comparable path → the file that answers it */
  const served = new Map();
  for (const file of files) {
    if (file === '/_redirects' || file === '/_headers') continue;
    for (const path of servedPaths(file)) served.set(comparable(path), file);
  }

  const errors = [];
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
    const page = served.get(comparable(from));
    if (page) errors.push(`${where}: hides ${page}; a built page always wins over a redirect`);
    else if (to.startsWith('/') && comparable(to) === comparable(from)) errors.push(`${where}: redirects to itself`);
  }
  return { name: 'check:redirects', errors, notes: [`${rules} redirects checked against ${served.size} served paths`] };
}

if (isMain(import.meta.url)) await runGateCli(() => checkRedirects());
