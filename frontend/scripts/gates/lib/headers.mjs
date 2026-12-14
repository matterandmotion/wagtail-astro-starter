// @ts-check
// Evaluates a Workers static assets `_headers` file the way Cloudflare
// applies it: every rule whose pattern matches the URL, in file order;
// values of a header set by several rules are joined with ", "; `! Name`
// removes a header that earlier rules added. Patterns are paths (any host) or
// absolute https URLs; `*` matches anything, `:name` one segment.
// https://developers.cloudflare.com/workers/static-assets/headers/

/**
 * @typedef {{ pattern: string, set: [string, string][], detach: string[] }} HeaderRule
 */

/** @returns {HeaderRule[]} */
export function parseHeadersFile(/** @type {string} */ text) {
  /** @type {HeaderRule[]} */
  const rules = [];
  for (const line of text.split('\n')) {
    if (!line.trim() || line.trim().startsWith('#')) continue;
    if (!/^\s/.test(line)) {
      rules.push({ pattern: line.trim(), set: [], detach: [] });
      continue;
    }
    const rule = rules.at(-1);
    if (!rule) continue;
    const entry = line.trim();
    if (entry.startsWith('!')) {
      rule.detach.push(entry.slice(1).trim().toLowerCase());
    } else {
      const colon = entry.indexOf(':');
      if (colon > 0) rule.set.push([entry.slice(0, colon).trim().toLowerCase(), entry.slice(colon + 1).trim()]);
    }
  }
  return rules;
}

function patternMatches(/** @type {string} */ pattern, /** @type {URL} */ url) {
  const absolute = /^https:\/\//.test(pattern);
  if (!absolute && !pattern.startsWith('/')) return false;
  const source = pattern
    .split(/(\*|:[A-Za-z]\w*)/)
    .map((part) => (part === '*' ? '.*' : /^:[A-Za-z]/.test(part) ? '[^/]+' : part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')))
    .join('');
  const subject = absolute ? `${url.protocol}//${url.host}${url.pathname}` : url.pathname;
  return new RegExp(`^${source}$`).test(subject);
}

/**
 * The headers `_headers` adds to a static file served at `url`, by lowercase name.
 * @returns {Map<string, string>}
 */
export function effectiveHeaders(/** @type {string} */ text, /** @type {string} */ url) {
  const target = new URL(url);
  /** @type {Map<string, string>} */
  const headers = new Map();
  for (const rule of parseHeadersFile(text)) {
    if (!patternMatches(rule.pattern, target)) continue;
    for (const name of rule.detach) headers.delete(name);
    for (const [name, value] of rule.set) {
      const current = headers.get(name);
      headers.set(name, current === undefined ? value : `${current}, ${value}`);
    }
  }
  return headers;
}
