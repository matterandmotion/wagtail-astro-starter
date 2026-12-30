import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { startMockCms } from '../scripts/mock-cms.mjs';
import { CmsError, createCmsClient, type CmsClient } from '../src/lib/cms/client.ts';
import { loadPreview, previewHeaders } from '../src/lib/preview.ts';
import { fixtureEntry, fixtureGlobals } from './helpers.ts';

const params = (query: string) => new URLSearchParams(query);
const VALID = 'content_type=pages.standardpage&token=preview-4';
const config = { cmsUrl: 'https://cms.example.com', token: 'preview-token' };

function fakeClient(preview: CmsClient['preview'], globals: CmsClient['globals'] = async () => fixtureGlobals()) {
  return () => ({ preview, globals });
}

describe('loadPreview', () => {
  it('returns the draft and the globals', async () => {
    const entry = fixtureEntry('page:4');
    const preview = vi.fn(async () => ({ schema_version: 1 as const, entry }));
    const result = await loadPreview(params(VALID), config, fakeClient(preview));
    expect(result).toMatchObject({ ok: true, entry: { id: 'page:4' }, globals: { site: { status: 'staging' } } });
    expect(preview).toHaveBeenCalledWith('pages.standardpage', 'preview-4');
  });

  it.each(['', 'content_type=pages.standardpage', 'token=abc', `content_type=x&token=${'a'.repeat(600)}`])(
    'answers 400 for an incomplete link (%s) without calling the CMS',
    async (query) => {
      const create = vi.fn();
      expect(await loadPreview(params(query), config, create)).toMatchObject({ ok: false, status: 400 });
      expect(create).not.toHaveBeenCalled();
    },
  );

  it('answers 500 when the Worker has no CMS_URL or token', async () => {
    const create = vi.fn();
    expect(await loadPreview(params(VALID), { cmsUrl: undefined, token: 'x' }, create)).toMatchObject({ status: 500 });
    expect(await loadPreview(params(VALID), { cmsUrl: 'https://cms.example.com', token: '' }, create)).toMatchObject({ status: 500 });
    expect(create).not.toHaveBeenCalled();
  });

  it.each([
    [new CmsError('invalid_token', { status: 400, code: 'invalid_token' }), 404],
    [new CmsError('preview_not_found', { status: 404, code: 'preview_not_found' }), 404],
    [new CmsError('timed out', { retryable: true }), 503],
    [new CmsError('HTTP 502', { status: 502, retryable: true }), 503],
    [new CmsError('unauthorized', { status: 401, code: 'unauthorized' }), 502],
    [new CmsError('does not match the contract'), 502],
  ])('maps %s to %i', async (error, status) => {
    const result = await loadPreview(
      params(VALID),
      config,
      fakeClient(async () => {
        throw error;
      }),
    );
    expect(result).toMatchObject({ ok: false, status });
  });

  it('rethrows what is not a CMS error (a bug, not a CMS failure)', async () => {
    const preview = async () => {
      throw new TypeError('boom');
    };
    await expect(loadPreview(params(VALID), config, fakeClient(preview))).rejects.toThrow('boom');
  });
});

describe('previewHeaders', () => {
  it('never caches or indexes, and lets only the CMS frame the page', () => {
    expect(previewHeaders('https://cms.example.com/some/path')).toEqual({
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'X-Robots-Tag': 'noindex, nofollow',
      'Content-Security-Policy': "frame-ancestors 'self' https://cms.example.com",
      'Referrer-Policy': 'no-referrer',
      'X-Content-Type-Options': 'nosniff',
    });
  });

  it('lets every loopback name of a local CMS frame the page, for the same port', () => {
    const local = "frame-ancestors 'self' http://localhost:8000 http://127.0.0.1:8000 http://[::1]:8000";
    expect(previewHeaders('http://127.0.0.1:8000')['Content-Security-Policy']).toBe(local);
    expect(previewHeaders('http://localhost:8000/')['Content-Security-Policy']).toBe(local);
    expect(previewHeaders('http://[::1]:8000')['Content-Security-Policy']).toBe(local);
    expect(previewHeaders('http://localhost')['Content-Security-Policy']).toBe(
      "frame-ancestors 'self' http://localhost http://127.0.0.1 http://[::1]",
    );
  });

  it('never widens framing for a CMS that only looks local', () => {
    for (const cmsUrl of ['https://localhost.example.com', 'https://cms.localhost.example', 'https://127.0.0.1.example']) {
      expect(previewHeaders(cmsUrl)['Content-Security-Policy']).toBe(`frame-ancestors 'self' ${new URL(cmsUrl).origin}`);
    }
  });

  it('falls back to same-origin framing without a valid CMS_URL', () => {
    expect(previewHeaders(undefined)['Content-Security-Policy']).toBe("frame-ancestors 'self'");
    expect(previewHeaders('not a url')['Content-Security-Policy']).toBe("frame-ancestors 'self'");
  });
});

describe('preview against the mock CMS', () => {
  let mock: Awaited<ReturnType<typeof startMockCms>>;
  beforeAll(async () => {
    mock = await startMockCms();
  });
  afterAll(() => mock.close());

  const client = (options: { baseUrl: string; token: string }) =>
    createCmsClient({ ...options, attempts: 2, retryDelayMs: 1, timeoutMs: 2000 });

  it('renders data for a valid token', async () => {
    const result = await loadPreview(params(VALID), { cmsUrl: mock.url, token: mock.token }, client);
    expect(result).toMatchObject({ ok: true, entry: { id: 'page:4', path: '/about/' } });
  });

  it('answers 404 for an expired or unknown token', async () => {
    const result = await loadPreview(params('content_type=pages.standardpage&token=expired'), { cmsUrl: mock.url, token: mock.token }, client);
    expect(result).toMatchObject({ ok: false, status: 404 });
  });

  it('answers 502 when the Worker token is wrong', async () => {
    const result = await loadPreview(params(VALID), { cmsUrl: mock.url, token: 'wrong' }, client);
    expect(result).toMatchObject({ ok: false, status: 502 });
  });

  it('answers 503 when the backend is down', async () => {
    const down = await startMockCms();
    const url = down.url;
    await down.close();
    const result = await loadPreview(params(VALID), { cmsUrl: url, token: mock.token }, client);
    expect(result).toMatchObject({ ok: false, status: 503 });
  });

  it('keeps the preview token out of error messages', async () => {
    const errors: unknown[] = [];
    const spy = vi.spyOn(console, 'error').mockImplementation((value) => errors.push(value));
    await loadPreview(params('content_type=pages.standardpage&token=secret-token-123'), { cmsUrl: mock.url, token: mock.token }, client);
    spy.mockRestore();
    expect(JSON.stringify(errors)).not.toContain('secret-token-123');
    expect(JSON.stringify(errors)).toContain('GET preview');
  });
});
