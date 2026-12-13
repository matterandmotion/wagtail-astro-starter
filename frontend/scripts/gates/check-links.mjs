// @ts-check
// Every internal link in the built pages must resolve to a built page, a
// file, or a redirect. Paths served by the Worker or Cloudflare at runtime
// (/media/, /api/, /cdn-cgi/) are not part of the static output.
import { readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { findTags, isMain, listSiteFiles, runGateCli } from './lib/html.mjs';
import { ASSETS_DIR } from '../lib/paths.mjs';

const RUNTIME_PREFIXES = ['/media/', '/api/', '/cdn-cgi/'];
const LINK_ATTRIBUTES = /** @type {const} */ ([
  ['a', 'href'],
  ['link', 'href'],
  ['area', 'href'],
  ['form', 'action'],
]);

/** Sources of the redirects in _redirects ("from to status" per line). */
function redirectSources(/** @type {string} */ text) {
  return new Set(
    text
      .split('\n')
      .map((line) => line.trim())
      .filter((line) => line && !line.startsWith('#'))
      .map((line) => line.split(/\s+/)[0] ?? ''),
  );
}

function safeDecode(/** @type {string} */ path) {
  try {
    return decodeURI(path);
  } catch {
    return path;
  }
}

export async function checkLinks({ assetsDir = ASSETS_DIR } = {}) {
  const files = new Set(await listSiteFiles(assetsDir));
  const redirects = files.has('/_redirects') ? redirectSources(await readFile(join(assetsDir, '_redirects'), 'utf8')) : new Set();
  const pages = [...files].filter((file) => file.endsWith('.html'));

  const resolves = (/** @type {string} */ path) =>
    [path, safeDecode(path), encodeURI(safeDecode(path))].some((candidate) => {
      const bare = candidate.replace(/\/$/, '');
      return (
        files.has(candidate) ||
        files.has(`${bare}/index.html`) ||
        files.has(`${bare}.html`) ||
        redirects.has(candidate) ||
        redirects.has(bare) ||
        redirects.has(`${bare}/`)
      );
    });

  const errors = [];
  let checked = 0;
  for (const page of pages) {
    const html = await readFile(join(assetsDir, page), 'utf8');
    for (const [tag, attribute] of LINK_ATTRIBUTES) {
      for (const attributes of findTags(html, tag)) {
        const value = attributes[attribute]?.trim();
        if (!value || !value.startsWith('/') || value.startsWith('//')) continue;
        const path = value.replace(/[?#].*$/, '') || '/';
        if (RUNTIME_PREFIXES.some((prefix) => path.startsWith(prefix))) continue;
        checked++;
        if (!resolves(path)) errors.push(`${page}: <${tag} ${attribute}="${value}"> does not resolve to a page, file or redirect`);
      }
    }
  }
  return { name: 'check:links', errors, notes: [`${checked} internal links on ${pages.length} pages`] };
}

if (isMain(import.meta.url)) await runGateCli(() => checkLinks());
