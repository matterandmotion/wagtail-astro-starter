import { describe, expect, it, vi } from 'vitest';
import { handleMedia, mediaKey, parseRange, type MediaDeps } from '../src/lib/media.ts';

const ETAG = '"0123456789abcdef"';
const UPLOADED = new Date('2026-12-01T10:00:00.250Z');

interface StoredObject {
  body: Uint8Array;
  contentType?: string;
}

/** An in-memory R2 bucket with just enough of get/head for the handler. */
function fakeBucket(objects: Record<string, StoredObject>) {
  const meta = (key: string, { body, contentType }: StoredObject) => ({
    key,
    size: body.byteLength,
    httpEtag: ETAG,
    etag: ETAG.slice(1, -1),
    uploaded: UPLOADED,
    httpMetadata: contentType ? { contentType } : {},
  });
  const bucket = {
    head: vi.fn(async (key: string) => (objects[key] ? meta(key, objects[key]) : null)),
    get: vi.fn(async (key: string, options?: { range?: { offset: number; length: number } }) => {
      const object = objects[key];
      if (!object) return null;
      const { offset = 0, length = object.body.byteLength } = options?.range ?? {};
      return { ...meta(key, object), body: new Response(object.body.slice(offset, offset + length)).body };
    }),
  };
  return bucket;
}

/** A cache that stores full responses and answers like the Workers Cache API for the cases used here. */
function fakeCache() {
  const store = new Map<string, Response>();
  return {
    store,
    put: vi.fn(async (request: Request, response: Response) => {
      store.set(request.url, response);
    }),
    match: vi.fn(async (request: Request) => {
      const hit = store.get(request.url);
      if (!hit) return undefined;
      if (request.headers.get('If-None-Match') === hit.headers.get('ETag')) {
        return new Response(null, { status: 304, headers: hit.headers });
      }
      return hit.clone();
    }),
  };
}

const BYTES = new TextEncoder().encode('0123456789'.repeat(10));

function setup(objects: Record<string, StoredObject> = { 'media/original_images/photo.jpg': { body: BYTES, contentType: 'image/jpeg' } }) {
  const bucket = fakeBucket(objects);
  const pending: Promise<unknown>[] = [];
  const deps: MediaDeps = { bucket: bucket as unknown as MediaDeps['bucket'], waitUntil: (promise) => pending.push(promise) };
  return { bucket, deps, pending };
}

const request = (path: string, init: RequestInit = {}) => new Request(`https://www.example.com${path}`, init);
const PHOTO = '/media/original_images/photo.jpg';

describe('mediaKey', () => {
  it('maps the path to the R2 key, decoding each segment', () => {
    expect(mediaKey('/media/original_images/photo.jpg')).toBe('media/original_images/photo.jpg');
    expect(mediaKey('/media/documents/annual%20report.pdf')).toBe('media/documents/annual report.pdf');
    expect(mediaKey('/media/images/caf%C3%A9.width-800.jpg')).toBe('media/images/café.width-800.jpg');
  });

  it.each([
    ['/media/', 'empty key'],
    ['/media/a//b.jpg', 'empty segment'],
    ['/media/a/', 'trailing slash'],
    ['/media/%2e%2e/secret', 'encoded dot segment'],
    ['/media/./a.jpg', 'dot segment'],
    ['/media/a%2Fb.jpg', 'encoded slash'],
    ['/media/a%5Cb.jpg', 'backslash'],
    ['/media/a%00.jpg', 'control character'],
    ['/media/%E0%A4%A.jpg', 'malformed escape'],
    [`/media/${'a'.repeat(1100)}`, 'longer than R2 allows'],
    ['/other/a.jpg', 'outside /media/'],
  ])('rejects %s (%s)', (path) => {
    expect(mediaKey(path)).toBeNull();
  });
});

describe('parseRange', () => {
  it.each([
    ['bytes=0-9', { offset: 0, length: 10 }],
    ['bytes=90-', { offset: 90, length: 10 }],
    ['bytes=95-200', { offset: 95, length: 5 }],
    ['bytes=-5', { offset: 95, length: 5 }],
    ['bytes=-500', { offset: 0, length: 100 }],
  ])('%s of 100 bytes', (header, range) => {
    expect(parseRange(header, 100)).toEqual(range);
  });

  it('reports ranges outside the file as unsatisfiable', () => {
    expect(parseRange('bytes=100-', 100)).toBe('unsatisfiable');
    expect(parseRange('bytes=-0', 100)).toBe('unsatisfiable');
    expect(parseRange('bytes=0-0', 0)).toBe('unsatisfiable');
  });

  it('ignores what it does not serve: no header, several ranges, other units, bad syntax', () => {
    expect(parseRange(null, 100)).toBeNull();
    expect(parseRange('bytes=0-1,5-6', 100)).toBeNull();
    expect(parseRange('items=0-1', 100)).toBeNull();
    expect(parseRange('bytes=5-2', 100)).toBeNull();
    expect(parseRange('bytes=-', 100)).toBeNull();
  });
});

describe('handleMedia', () => {
  it('serves the object with immutable caching and safe headers', async () => {
    const { deps } = setup();
    const response = await handleMedia(request(PHOTO), deps);
    expect(response.status).toBe(200);
    expect(Object.fromEntries(response.headers)).toMatchObject({
      'content-type': 'image/jpeg',
      'content-length': '100',
      etag: ETAG,
      'last-modified': 'Tue, 01 Dec 2026 10:00:00 GMT',
      'accept-ranges': 'bytes',
      'cache-control': 'public, max-age=31536000, immutable',
      'x-content-type-options': 'nosniff',
      'content-security-policy': "default-src 'none'; style-src 'unsafe-inline'",
    });
    expect(response.headers.has('content-disposition')).toBe(false);
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(BYTES);
  });

  it('answers HEAD with the headers and no body, from one metadata read', async () => {
    const { deps, bucket } = setup();
    const response = await handleMedia(request(PHOTO, { method: 'HEAD' }), deps);
    expect(response.status).toBe(200);
    expect(response.headers.get('content-length')).toBe('100');
    expect(response.headers.get('etag')).toBe(ETAG);
    expect(response.body).toBeNull();
    expect(bucket.get).not.toHaveBeenCalled();
  });

  it.each([ETAG, `W/${ETAG}`, `"other", ${ETAG}`, '*'])('answers 304 for If-None-Match: %s', async (tag) => {
    const { deps, bucket } = setup();
    const response = await handleMedia(request(PHOTO, { headers: { 'If-None-Match': tag } }), deps);
    expect(response.status).toBe(304);
    expect(response.headers.get('etag')).toBe(ETAG);
    expect(response.headers.has('content-length')).toBe(false);
    expect(bucket.get).not.toHaveBeenCalled();
  });

  it('answers 304 for If-Modified-Since at or after the upload, 200 before it', async () => {
    const { deps } = setup();
    const at = await handleMedia(request(PHOTO, { headers: { 'If-Modified-Since': 'Tue, 01 Dec 2026 10:00:00 GMT' } }), deps);
    expect(at.status).toBe(304);
    const before = await handleMedia(request(PHOTO, { headers: { 'If-Modified-Since': 'Tue, 01 Dec 2026 09:59:59 GMT' } }), deps);
    expect(before.status).toBe(200);
  });

  it('serves a byte range as 206 with Content-Range', async () => {
    const { deps, bucket } = setup();
    const response = await handleMedia(request(PHOTO, { headers: { Range: 'bytes=10-19' } }), deps);
    expect(response.status).toBe(206);
    expect(response.headers.get('content-range')).toBe('bytes 10-19/100');
    expect(response.headers.get('content-length')).toBe('10');
    expect(await response.text()).toBe('0123456789');
    expect(bucket.get).toHaveBeenCalledWith('media/original_images/photo.jpg', { range: { offset: 10, length: 10 } });
  });

  it('answers 416 for a range past the end', async () => {
    const { deps } = setup();
    const response = await handleMedia(request(PHOTO, { headers: { Range: 'bytes=500-' } }), deps);
    expect(response.status).toBe(416);
    expect(response.headers.get('content-range')).toBe('bytes */100');
    expect(response.headers.get('cache-control')).toBe('no-store');
  });

  it('sends the whole file for ranges it does not serve, or when If-Range no longer matches', async () => {
    const { deps } = setup();
    const multi = await handleMedia(request(PHOTO, { headers: { Range: 'bytes=0-1,4-5' } }), deps);
    expect(multi.status).toBe(200);
    expect(multi.headers.get('content-length')).toBe('100');
    const stale = await handleMedia(request(PHOTO, { headers: { Range: 'bytes=0-1', 'If-Range': '"older"' } }), deps);
    expect(stale.status).toBe(200);
    const current = await handleMedia(request(PHOTO, { headers: { Range: 'bytes=0-1', 'If-Range': ETAG } }), deps);
    expect(current.status).toBe(206);
  });

  it('answers 404 for missing objects and invalid keys without reading R2 for the latter', async () => {
    const { deps, bucket } = setup();
    expect((await handleMedia(request('/media/original_images/missing.jpg'), deps)).status).toBe(404);
    expect((await handleMedia(request('/media/original_images/missing.jpg', { method: 'HEAD' }), deps)).status).toBe(404);
    expect((await handleMedia(request('/media/a%2F..%2Fb'), deps)).status).toBe(404);
    expect((await handleMedia(request('/media/'), deps)).status).toBe(404);
    expect(bucket.get).toHaveBeenCalledTimes(1);
  });

  it.each(['POST', 'PUT', 'DELETE', 'OPTIONS'])('answers 405 to %s', async (method) => {
    const { deps, bucket } = setup();
    const response = await handleMedia(request(PHOTO, { method }), deps);
    expect(response.status).toBe(405);
    expect(response.headers.get('allow')).toBe('GET, HEAD');
    expect(bucket.head).not.toHaveBeenCalled();
  });

  it('downloads documents except PDFs, as Wagtail serves them', async () => {
    const { deps } = setup({
      'media/documents/report.pdf': { body: BYTES, contentType: 'application/pdf' },
      'media/documents/page.html': { body: BYTES, contentType: 'text/html' },
      'media/documents/blob': { body: BYTES },
    });
    const pdf = await handleMedia(request('/media/documents/report.pdf'), deps);
    expect(pdf.headers.has('content-disposition')).toBe(false);
    const html = await handleMedia(request('/media/documents/page.html'), deps);
    expect(html.headers.get('content-disposition')).toBe('attachment');
    const blob = await handleMedia(request('/media/documents/blob'), deps);
    expect(blob.headers.get('content-type')).toBe('application/octet-stream');
    expect(blob.headers.get('content-disposition')).toBe('attachment');
  });

  it('adds X-Robots-Tag when asked to', async () => {
    const { deps } = setup();
    expect((await handleMedia(request(PHOTO), { ...deps, robots: 'noindex' })).headers.get('x-robots-tag')).toBe('noindex');
    expect((await handleMedia(request(PHOTO), { ...deps, robots: null })).headers.has('x-robots-tag')).toBe(false);
  });

  it('never caches X-Robots-Tag, so going live takes effect at once', async () => {
    const { deps, pending } = setup();
    const cache = fakeCache();
    // Cached while the site was in staging.
    const staging = await handleMedia(request(PHOTO), { ...deps, cache, robots: 'noindex' });
    expect(staging.headers.get('x-robots-tag')).toBe('noindex');
    await staging.arrayBuffer();
    await Promise.all(pending);
    expect(cache.store.get(`https://www.example.com${PHOTO}`)!.headers.has('x-robots-tag')).toBe(false);

    // Live: the same cached file is now indexable, and a HEAD agrees.
    const live = await handleMedia(request(PHOTO), { ...deps, cache, robots: null });
    expect(live.status).toBe(200);
    expect(live.headers.has('x-robots-tag')).toBe(false);
    expect(await live.text()).toHaveLength(100);
    const head = await handleMedia(request(PHOTO, { method: 'HEAD' }), { ...deps, cache, robots: 'noindex' });
    expect(head.headers.get('x-robots-tag')).toBe('noindex');
  });

  it('drops a noindex cached before the header was set per request', async () => {
    const { deps } = setup();
    const cache = fakeCache();
    cache.store.set(`https://www.example.com${PHOTO}`, new Response('old', { headers: { 'X-Robots-Tag': 'noindex', ETag: ETAG } }));
    const response = await handleMedia(request(PHOTO), { ...deps, cache, robots: null });
    expect(response.headers.has('x-robots-tag')).toBe(false);
    expect(await response.text()).toBe('old');
  });

  it('stores full responses in the edge cache and answers later requests from it', async () => {
    const { deps, bucket, pending } = setup();
    const cache = fakeCache();
    const withCache = { ...deps, cache };
    const first = await handleMedia(request(`${PHOTO}?v=1`), withCache);
    expect(await first.text()).toHaveLength(100);
    await Promise.all(pending);
    expect(cache.put).toHaveBeenCalledTimes(1);
    expect(cache.put.mock.calls[0]![0].url).toBe(`https://www.example.com${PHOTO}`);

    const second = await handleMedia(request(PHOTO), withCache);
    expect(second.status).toBe(200);
    expect(await second.text()).toHaveLength(100);
    const head = await handleMedia(request(PHOTO, { method: 'HEAD' }), withCache);
    expect(head.status).toBe(200);
    expect(head.body).toBeNull();
    const revalidated = await handleMedia(request(PHOTO, { headers: { 'If-None-Match': ETAG } }), withCache);
    expect(revalidated.status).toBe(304);
    expect(bucket.get).toHaveBeenCalledTimes(1);
    expect(bucket.head).not.toHaveBeenCalled();
  });

  it('answers 503 without caching when R2 fails', async () => {
    const { deps } = setup();
    const error = vi.spyOn(console, 'error').mockImplementation(() => {});
    deps.bucket.get = async () => {
      throw new Error('R2 internal error');
    };
    const response = await handleMedia(request(PHOTO), deps);
    expect(error).toHaveBeenCalledWith(expect.objectContaining({ event: 'media.failed', key: 'media/original_images/photo.jpg' }));
    error.mockRestore();
    expect(response.status).toBe(503);
    expect(response.headers.get('cache-control')).toBe('no-store');
  });

  it('does not cache partial responses or large files', async () => {
    const big = new Uint8Array(16 * 1024 * 1024 + 1);
    const { deps, pending } = setup({ 'media/documents/big.pdf': { body: big, contentType: 'application/pdf' }, 'media/a.jpg': { body: BYTES } });
    const cache = fakeCache();
    await (await handleMedia(request('/media/a.jpg', { headers: { Range: 'bytes=0-1' } }), { ...deps, cache })).arrayBuffer();
    await (await handleMedia(request('/media/documents/big.pdf'), { ...deps, cache })).arrayBuffer();
    await Promise.all(pending);
    expect(cache.put).not.toHaveBeenCalled();
  });
});
