// @ts-check
// A stand-in for the Wagtail headless API (contract/README.md), serving the
// hand-written fixtures in test/fixtures/. Hashes and the manifest are
// computed the way the backend does, so editing a fixture changes its hash.
//
//   node scripts/mock-cms.mjs [--port 4399] [--fail <mode>[:<endpoint>]]
//
// Also for the Worker's runtime pieces in local preview: `GET preview` serves
// a fixture entry for the token `preview-{pk}` (e.g. preview-4), and
// `POST forms/{pk}/submissions` checks the signature like the backend (secret
// FORMS_SIGNING_SECRET, default "mock-signing-secret") and records it.
//
// Control endpoints (no auth), used by tests and scripts/prove-incremental.mjs:
//   GET  /__mock/state                      failure, rebuild token, request log, submissions
//   POST /__mock/fail     {"mode", "endpoint"?}   mode null clears it
//   POST /__mock/mutate   {"target": "page:4" | "globals" | "redirects", "set": {...}}
//   POST /__mock/remove   {"id": "page:22"}
//   POST /__mock/full-rebuild               changes full_rebuild_token
//   POST /__mock/reset                      reloads fixtures, clears failure and log
import { createHash, createHmac, timingSafeEqual } from 'node:crypto';
import { readdir, readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';

export const FAILURE_MODES = /** @type {const} */ ([
  '500',
  'timeout',
  '401',
  'malformed',
  'invalid-entry',
  'missing',
  'zero',
  'count-mismatch',
  'schema-version',
]);
const API = '/api/headless/v1/';
const DEFAULT_FIXTURES = fileURLToPath(new URL('../test/fixtures/', import.meta.url));

/** @typedef {Record<string, any>} Json */
/** @typedef {{ mode: (typeof FAILURE_MODES)[number], endpoint?: string } | null} Failure */

/** JSON with sorted keys and no whitespace, as the contract defines for hashes. */
export function canonicalJson(/** @type {unknown} */ value) {
  return JSON.stringify(value, (_key, inner) =>
    inner && typeof inner === 'object' && !Array.isArray(inner)
      ? Object.fromEntries(Object.keys(inner).sort().map((key) => [key, inner[key]]))
      : inner,
  );
}

/** Lowercase hex SHA-256 of the canonical JSON of `value` without its own `hash`. */
export function contractHash(/** @type {Json} */ value) {
  const { hash: _hash, ...rest } = value;
  return createHash('sha256').update(canonicalJson(rest), 'utf8').digest('hex');
}

/** Deep-merges plain objects; arrays and scalars are replaced. */
function merge(/** @type {Json} */ target, /** @type {Json} */ patch) {
  for (const [key, value] of Object.entries(patch)) {
    const current = target[key];
    if (value && typeof value === 'object' && !Array.isArray(value) && current && typeof current === 'object') {
      merge(current, value);
    } else {
      target[key] = value;
    }
  }
  return target;
}

async function loadFixtures(/** @type {string} */ dir) {
  const read = async (/** @type {string} */ file) => JSON.parse(await readFile(join(dir, file), 'utf8'));
  const files = (await readdir(join(dir, 'entries'))).filter((file) => file.endsWith('.json')).sort();
  /** @type {Map<string, Json>} */
  const entries = new Map();
  for (const file of files) {
    const entry = await read(join('entries', file));
    entries.set(entry.id, entry);
  }
  return { entries, globals: await read('globals.json'), redirects: await read('redirects.json') };
}

/**
 * @param {{ port?: number, host?: string, fixturesDir?: string, token?: string, signingSecret?: string, failure?: Failure }} [options]
 */
export async function startMockCms(options = {}) {
  const fixturesDir = options.fixturesDir ?? DEFAULT_FIXTURES;
  const token = options.token ?? 'mock-token';
  const signingSecret = options.signingSecret ?? 'mock-signing-secret';
  /** @type {Map<string, Json>} submission_id → submission, as the backend stores them */
  const submissions = new Map();
  let data = await loadFixtures(fixturesDir);
  /** @type {Failure} */
  let failure = options.failure ?? null;
  let rebuilds = 1;
  /** @type {{ endpoint: string, ids?: string[] }[]} */
  let requests = [];
  const sockets = new Set();

  const withHash = (/** @type {Json} */ value) => ({ schema_version: 1, ...value, hash: contractHash(value) });
  const entryWithHash = (/** @type {Json} */ entry) => ({ ...entry, hash: contractHash(entry) });

  function manifest() {
    const entries = [...data.entries.values()].map((entry) => ({
      id: entry.id,
      hash: contractHash(entry),
      path: entry.path,
      type: entry.type,
    }));
    return {
      schema_version: 1,
      generated_at: new Date().toISOString().replace(/\.\d+Z$/, 'Z'),
      full_rebuild_token: `1:${rebuilds}`,
      globals_hash: contractHash(data.globals),
      redirects_hash: contractHash(data.redirects),
      count: entries.length,
      entries,
    };
  }

  /** @returns {[number, unknown]} */
  function api(
    /** @type {string} */ endpoint,
    /** @type {URLSearchParams} */ query,
    /** @type {{ endpoint: string, ids?: string[] }} */ record,
  ) {
    switch (endpoint) {
      case 'manifest':
        return [200, manifest()];
      case 'globals':
        return [200, withHash(data.globals)];
      case 'redirects':
        return [200, withHash(data.redirects)];
      case 'entries': {
        const ids = (query.get('ids') ?? '').split(',').filter(Boolean);
        record.ids = ids;
        if (ids.length === 0 || ids.length > 100) return [400, { error: { code: 'bad_request', message: '1 to 100 ids' } }];
        const items = ids.flatMap((id) => {
          const entry = data.entries.get(id);
          return entry ? [entryWithHash(entry)] : [];
        });
        return [200, { schema_version: 1, items, missing: ids.filter((id) => !data.entries.has(id)) }];
      }
      case 'preview': {
        if (!query.get('content_type') || !query.get('token')) {
          return [400, { error: { code: 'invalid_request', message: 'content_type and token are required' } }];
        }
        const entry = data.entries.get(`page:${/^preview-(\d+)$/.exec(query.get('token') ?? '')?.[1]}`);
        if (!entry) return [400, { error: { code: 'invalid_token', message: 'Invalid or expired preview token' } }];
        return [200, { schema_version: 1, entry: entryWithHash(entry) }];
      }
      default:
        return [404, { error: { code: 'not_found', message: `No endpoint ${endpoint}` } }];
    }
  }

  /**
   * POST forms/{pk}/submissions: signed by the Worker's queue consumer, no
   * bearer token (contract). Field values are not validated here. Like the
   * backend, a signed, well-formed submission is always stored; one for a
   * page that is not a form is flagged for review.
   * @returns {[number, unknown]}
   */
  function submit(/** @type {string} */ pk, /** @type {import('node:http').IncomingHttpHeaders} */ headers, /** @type {string} */ body) {
    const timestamp = String(headers['x-headless-timestamp'] ?? '');
    const expected = Buffer.from(`sha256=${createHmac('sha256', signingSecret).update(`${timestamp}.${body}`).digest('hex')}`);
    const given = Buffer.from(String(headers['x-headless-signature'] ?? ''));
    const fresh = Math.abs(Date.now() / 1000 - Number(timestamp)) <= 300;
    if (!fresh || given.length !== expected.length || !timingSafeEqual(given, expected)) {
      return [401, { error: { code: 'bad_signature', message: 'Bad signature or stale timestamp' } }];
    }
    /** @type {Json} */
    let payload;
    try {
      payload = JSON.parse(body);
    } catch {
      return [400, { error: { code: 'invalid_payload', message: 'Not JSON' } }];
    }
    if (typeof payload?.submission_id !== 'string' || typeof payload.data !== 'object') {
      return [400, { error: { code: 'invalid_payload', message: 'submission_id and data are required' } }];
    }
    if (submissions.has(payload.submission_id)) return [200, { submission_id: payload.submission_id, status: 'duplicate' }];
    const review = data.entries.get(`page:${pk}`)?.type === 'pages.FormPage' ? null : 'form_missing';
    submissions.set(payload.submission_id, { form_id: Number(pk), review, ...payload });
    return [201, { submission_id: payload.submission_id, status: 'stored', review }];
  }

  /** Applies a failure that changes the body of an otherwise valid response. */
  function corrupt(/** @type {string} */ endpoint, /** @type {any} */ body) {
    if (!failure || (failure.endpoint && failure.endpoint !== endpoint)) return body;
    switch (failure.mode) {
      case 'schema-version':
        return { ...body, schema_version: 2 };
      case 'zero':
        return endpoint === 'manifest' ? { ...body, count: 0, entries: [] } : body;
      case 'count-mismatch':
        return endpoint === 'manifest' ? { ...body, count: body.count + 1 } : body;
      case 'missing':
        return endpoint === 'entries' && body.items.length > 0
          ? { ...body, items: body.items.slice(1), missing: [body.items[0].id] }
          : body;
      case 'invalid-entry':
        return endpoint === 'entries' && body.items.length > 0
          ? { ...body, items: [merge(structuredClone(body.items[0]), { seo: { canonical: 'not a url' } }), ...body.items.slice(1)] }
          : body;
      default:
        return body;
    }
  }

  async function readText(/** @type {import('node:http').IncomingMessage} */ req) {
    let text = '';
    for await (const chunk of req) text += chunk;
    return text;
  }

  async function readBody(/** @type {import('node:http').IncomingMessage} */ req) {
    const text = await readText(req);
    return text ? JSON.parse(text) : {};
  }

  /** @returns {Promise<[number, unknown]>} */
  async function control(/** @type {string} */ action, /** @type {import('node:http').IncomingMessage} */ req) {
    if (action === 'state') {
      return [200, { failure, full_rebuild_token: `1:${rebuilds}`, requests, submissions: [...submissions.values()] }];
    }
    if (req.method !== 'POST') return [405, { error: { code: 'method_not_allowed', message: 'POST only' } }];
    const body = await readBody(req);
    switch (action) {
      case 'fail':
        if (body.mode !== null && !FAILURE_MODES.includes(body.mode)) return [400, { error: { code: 'bad_mode', message: `Modes: ${FAILURE_MODES.join(', ')}` } }];
        failure = body.mode === null ? null : { mode: body.mode, ...(body.endpoint ? { endpoint: body.endpoint } : {}) };
        return [200, { failure }];
      case 'mutate': {
        const target =
          body.target === 'globals' ? data.globals : body.target === 'redirects' ? data.redirects : data.entries.get(body.target);
        if (!target) return [404, { error: { code: 'not_found', message: `No ${body.target}` } }];
        merge(target, body.set ?? {});
        return [200, { target: body.target, hash: contractHash(target) }];
      }
      case 'remove':
        return [data.entries.delete(body.id) ? 200 : 404, { removed: body.id }];
      case 'full-rebuild':
        rebuilds++;
        return [200, { full_rebuild_token: `1:${rebuilds}` }];
      case 'reset':
        data = await loadFixtures(fixturesDir);
        failure = null;
        requests = [];
        submissions.clear();
        return [200, { reset: true }];
      default:
        return [404, { error: { code: 'not_found', message: `No control action ${action}` } }];
    }
  }

  const server = createServer(async (req, res) => {
    const url = new URL(req.url ?? '/', 'http://mock');
    const send = (/** @type {number} */ status, /** @type {unknown} */ body, raw = false) => {
      res.writeHead(status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
      res.end(raw ? String(body) : JSON.stringify(body));
    };
    try {
      if (url.pathname.startsWith('/__mock/')) {
        const [status, body] = await control(url.pathname.slice('/__mock/'.length), req);
        return send(status, body);
      }
      if (!url.pathname.startsWith(API)) return send(404, { error: { code: 'not_found', message: 'Not found' } });
      const endpoint = url.pathname.slice(API.length).replace(/\/$/, '');
      const record = { endpoint };
      requests.push(record);

      const failing = failure && (!failure.endpoint || failure.endpoint === endpoint) ? failure.mode : null;
      if (failing === 'timeout') return; // Never answer; the client's timeout fires.
      if (failing === '500') return send(500, { error: { code: 'server_error', message: 'Injected failure' } });
      const form = /^forms\/(\d+)\/submissions$/.exec(endpoint);
      if (form?.[1] && req.method === 'POST') return send(...submit(form[1], req.headers, await readText(req)));
      if (req.headers.authorization !== `Bearer ${token}` || failing === '401') {
        return send(401, { error: { code: 'unauthorized', message: 'Invalid or missing build token' } });
      }
      if (failing === 'malformed') return send(200, '{"schema_version": 1, "items": [', true);
      const [status, body] = api(endpoint, url.searchParams, record);
      return send(status, status === 200 ? corrupt(endpoint, body) : body);
    } catch (error) {
      return send(500, { error: { code: 'mock_error', message: String(error) } });
    }
  });
  server.on('connection', (socket) => {
    sockets.add(socket);
    socket.on('close', () => sockets.delete(socket));
  });

  await new Promise((resolve) => server.listen(options.port ?? 0, options.host ?? '127.0.0.1', () => resolve(undefined)));
  const address = /** @type {import('node:net').AddressInfo} */ (server.address());
  return {
    url: `http://${address.address}:${address.port}`,
    token,
    async close() {
      for (const socket of sockets) socket.destroy();
      await new Promise((resolve) => server.close(() => resolve(undefined)));
    },
  };
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const { values } = parseArgs({
    options: { port: { type: 'string', default: '4399' }, fail: { type: 'string' } },
  });
  const [mode, endpoint] = (values.fail ?? '').split(':');
  const mock = await startMockCms({
    port: Number(values.port),
    token: process.env.CMS_BUILD_TOKEN || undefined,
    signingSecret: process.env.FORMS_SIGNING_SECRET || undefined,
    failure: mode ? { mode: /** @type {any} */ (mode), ...(endpoint ? { endpoint } : {}) } : null,
  });
  console.log(`Mock CMS on ${mock.url} (token: ${mock.token})`);
  process.on('SIGINT', () => mock.close().then(() => process.exit(0)));
  process.on('SIGTERM', () => mock.close().then(() => process.exit(0)));
}
