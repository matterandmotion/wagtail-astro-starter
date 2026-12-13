// /media/{key}: files uploaded in Wagtail (images, renditions, documents),
// served from the site's R2 bucket (key "media/{key}", as the backend's
// storage writes them). Wagtail names files once and never rewrites them, so
// responses are immutable; the Cache API keeps them at the edge to save R2
// reads. Range and conditional requests are answered here on a cache miss and
// by the cache on a hit.
//
// This runs in src/worker.ts before Astro: with `trailingSlash: 'always'` an
// Astro route would never match a path like /media/photo.jpg.

export const MEDIA_PREFIX = '/media/';

/** Cached at the edge only up to this size: larger bodies are streamed straight from R2. */
const MAX_CACHED_BYTES = 16 * 1024 * 1024;
/** R2's limit for object keys. */
const MAX_KEY_BYTES = 1024;
/** Wagtail's default WAGTAILDOCS_INLINE_CONTENT_TYPES; other documents download. */
const INLINE_DOCUMENT_TYPES = new Set(['application/pdf']);

export interface MediaDeps {
  bucket: Pick<R2Bucket, 'get' | 'head'>;
  /** caches.default in the Worker; omit to skip edge caching. */
  cache?: Pick<Cache, 'match' | 'put'> | undefined;
  waitUntil(promise: Promise<unknown>): void;
  /** X-Robots-Tag for this host, or null when media may be indexed. */
  robots?: string | null;
}

type HeadObject = Pick<R2Object, 'size' | 'httpEtag' | 'uploaded' | 'httpMetadata' | 'key'>;

function textResponse(status: number, message: string, headers: Record<string, string> = {}): Response {
  return new Response(`${message}\n`, {
    status,
    headers: { 'Content-Type': 'text/plain; charset=utf-8', 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', ...headers },
  });
}

/**
 * The R2 key for a request path, or null when the path cannot name a stored
 * file: empty, `.`/`..` or empty segments, encoded slashes or backslashes,
 * control characters, malformed percent-encoding, longer than R2 allows.
 */
export function mediaKey(pathname: string): string | null {
  if (!pathname.startsWith(MEDIA_PREFIX)) return null;
  const rest = pathname.slice(MEDIA_PREFIX.length);
  if (rest === '') return null;
  const segments: string[] = [];
  for (const raw of rest.split('/')) {
    let segment: string;
    try {
      segment = decodeURIComponent(raw);
    } catch {
      return null;
    }
    if (segment === '' || segment === '.' || segment === '..' || /[/\\\u0000-\u001f\u007f]/.test(segment)) return null;
    segments.push(segment);
  }
  const key = `media/${segments.join('/')}`;
  return new TextEncoder().encode(key).byteLength <= MAX_KEY_BYTES ? key : null;
}

function contentType(object: HeadObject): string {
  return object.httpMetadata?.contentType || 'application/octet-stream';
}

function objectHeaders(object: HeadObject): Headers {
  const type = contentType(object);
  const headers = new Headers({
    'Content-Type': type,
    'Content-Length': String(object.size),
    ETag: object.httpEtag,
    'Last-Modified': object.uploaded.toUTCString(),
    'Accept-Ranges': 'bytes',
    'Cache-Control': 'public, max-age=31536000, immutable',
    'X-Content-Type-Options': 'nosniff',
    // As Wagtail serves documents: nothing a file contains (an SVG or HTML
    // upload, say) may run scripts or load anything when opened directly.
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'",
  });
  const { contentEncoding, contentLanguage } = object.httpMetadata ?? {};
  if (contentEncoding) headers.set('Content-Encoding', contentEncoding);
  if (contentLanguage) headers.set('Content-Language', contentLanguage);
  if (object.key.startsWith('media/documents/') && !INLINE_DOCUMENT_TYPES.has(type.split(';')[0]!.trim().toLowerCase())) {
    headers.set('Content-Disposition', 'attachment');
  }
  return headers;
}

/**
 * Sets X-Robots-Tag on the way out, never in the edge cache: a response
 * cached on the production host while the site was in staging would keep
 * its noindex for a year after going live. Responses cached before this
 * rule lose a stale header the same way.
 */
function withRobots(response: Response, robots: string | null | undefined): Response {
  if (!robots && !response.headers.has('X-Robots-Tag')) return response;
  const headers = new Headers(response.headers);
  if (robots) headers.set('X-Robots-Tag', robots);
  else headers.delete('X-Robots-Tag');
  return new Response(response.body, { status: response.status, statusText: response.statusText, headers });
}

function stripWeak(tag: string): string {
  return tag.startsWith('W/') ? tag.slice(2) : tag;
}

/** If-None-Match (weak comparison) or If-Modified-Since: true when the client's copy is current. */
export function notModified(request: Request, object: HeadObject): boolean {
  const ifNoneMatch = request.headers.get('If-None-Match');
  if (ifNoneMatch !== null) {
    const tags = ifNoneMatch.split(',').map((tag) => tag.trim());
    return tags.includes('*') || tags.some((tag) => stripWeak(tag) === stripWeak(object.httpEtag));
  }
  const since = Date.parse(request.headers.get('If-Modified-Since') ?? '');
  return Number.isFinite(since) && Math.floor(object.uploaded.getTime() / 1000) * 1000 <= since;
}

export type ByteRange = { offset: number; length: number };

/**
 * A single `bytes=` range of a `size`-byte file: the range, 'unsatisfiable'
 * (416), or null to send the whole file (no Range header, a range this
 * handler does not serve such as several ranges, or a syntax error, which
 * RFC 9110 says to ignore).
 */
export function parseRange(header: string | null, size: number): ByteRange | 'unsatisfiable' | null {
  if (header === null) return null;
  const match = /^bytes=([0-9]*)-([0-9]*)$/i.exec(header.trim());
  if (!match) return null;
  const first = match[1] ?? '';
  const last = match[2] ?? '';
  if (first === '' && last === '') return null;
  if (first === '') {
    const suffix = Number(last);
    if (suffix === 0 || size === 0) return 'unsatisfiable';
    const length = Math.min(suffix, size);
    return { offset: size - length, length };
  }
  const offset = Number(first);
  if (offset >= size) return 'unsatisfiable';
  const end = last === '' ? size - 1 : Math.min(Number(last), size - 1);
  if (end < offset) return null;
  return { offset, length: end - offset + 1 };
}

/** If-Range: serve the range only while the client's validator (an ETag here) is still current. */
function rangeStillValid(request: Request, object: HeadObject): boolean {
  const ifRange = request.headers.get('If-Range');
  return ifRange === null || ifRange.trim() === object.httpEtag;
}

/** The request for the edge cache: GET of the URL without its query, carrying only what the cache understands. */
function cacheRequest(url: URL, request: Request): Request {
  const headers = new Headers();
  for (const name of ['Range', 'If-Range', 'If-None-Match', 'If-Modified-Since']) {
    const value = request.headers.get(name);
    if (value !== null) headers.set(name, value);
  }
  return new Request(`${url.origin}${url.pathname}`, { headers });
}

function withoutBody(response: Response): Response {
  void response.body?.cancel();
  return new Response(null, { status: response.status, statusText: response.statusText, headers: response.headers });
}

export async function handleMedia(request: Request, deps: MediaDeps): Promise<Response> {
  if (request.method !== 'GET' && request.method !== 'HEAD') {
    return textResponse(405, 'Method Not Allowed', { Allow: 'GET, HEAD' });
  }
  const url = new URL(request.url);
  const key = mediaKey(url.pathname);
  if (key === null) return textResponse(404, 'Not Found');
  try {
    return withRobots(await serve(request, url, key, deps), deps.robots);
  } catch (error) {
    // R2 or the cache failed: a short uncached error, not the runtime's exception page.
    console.error({ event: 'media.failed', key, error: String(error) });
    return textResponse(503, 'Service Unavailable', { 'Retry-After': '5' });
  }
}

async function serve(request: Request, url: URL, key: string, deps: MediaDeps): Promise<Response> {
  const isHead = request.method === 'HEAD';

  const cached = await deps.cache?.match(cacheRequest(url, request));
  if (cached) return isHead ? withoutBody(cached) : cached;

  const rangeHeader = request.headers.get('Range');
  const conditional = request.headers.has('If-None-Match') || request.headers.has('If-Modified-Since');

  if (isHead || rangeHeader !== null || conditional) {
    const object = await deps.bucket.head(key);
    if (!object) return textResponse(404, 'Not Found');
    const headers = objectHeaders(object);
    if (notModified(request, object)) {
      headers.delete('Content-Length');
      return new Response(null, { status: 304, headers });
    }
    const range = isHead || !rangeStillValid(request, object) ? null : parseRange(rangeHeader, object.size);
    if (range === 'unsatisfiable') {
      return textResponse(416, 'Range Not Satisfiable', { 'Content-Range': `bytes */${object.size}`, 'Accept-Ranges': 'bytes' });
    }
    if (isHead) return new Response(null, { status: 200, headers });
    if (range) {
      const part = await deps.bucket.get(key, { range });
      if (!part) return textResponse(404, 'Not Found');
      headers.set('Content-Range', `bytes ${range.offset}-${range.offset + range.length - 1}/${object.size}`);
      headers.set('Content-Length', String(range.length));
      return new Response(part.body, { status: 206, headers });
    }
  }

  const object = await deps.bucket.get(key);
  if (!object) return textResponse(404, 'Not Found');
  const response = new Response(object.body, { status: 200, headers: objectHeaders(object) });
  if (deps.cache && object.size <= MAX_CACHED_BYTES) {
    deps.waitUntil(deps.cache.put(new Request(`${url.origin}${url.pathname}`), response.clone()));
  }
  return response;
}
