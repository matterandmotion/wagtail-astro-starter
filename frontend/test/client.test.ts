import { describe, expect, it, vi } from 'vitest';
import { CmsError, cmsOptionsFromEnv, createCmsClient, type CmsClientOptions } from '../src/lib/cms/client.ts';
import { fixtureEntries, manifestFor } from './helpers.ts';

const json = (body: unknown, status = 200) =>
  new Response(typeof body === 'string' ? body : JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });

function client(fetch: (url: URL, init: RequestInit) => Promise<Response>, options: Partial<CmsClientOptions> = {}) {
  const sleep = vi.fn(async (_ms: number) => {});
  const onRetry = vi.fn();
  const fetchMock = vi.fn(fetch);
  const cms = createCmsClient({
    baseUrl: 'https://cms.example.com/',
    token: 'secret',
    fetch: fetchMock as unknown as typeof globalThis.fetch,
    sleep,
    onRetry,
    ...options,
  });
  return { cms, fetchMock, sleep, onRetry };
}

const manifest = manifestFor(fixtureEntries());

describe('cmsOptionsFromEnv', () => {
  it('names every missing variable', () => {
    expect(() => cmsOptionsFromEnv({})).toThrow(/Missing CMS_URL and CMS_BUILD_TOKEN/);
    expect(() => cmsOptionsFromEnv({ CMS_URL: 'https://cms.example.com', CMS_BUILD_TOKEN: '  ' })).toThrow(
      /Missing CMS_BUILD_TOKEN\./,
    );
  });

  it('validates the optional timeout', () => {
    const env = { CMS_URL: 'https://cms.example.com', CMS_BUILD_TOKEN: 't' };
    expect(cmsOptionsFromEnv({ ...env, CMS_TIMEOUT_MS: '5000' }).timeoutMs).toBe(5000);
    expect(() => cmsOptionsFromEnv({ ...env, CMS_TIMEOUT_MS: 'soon' })).toThrow(/CMS_TIMEOUT_MS/);
  });
});

describe('createCmsClient', () => {
  it('sends the bearer token to the versioned API and validates the response', async () => {
    const { cms, fetchMock } = client(async () => json(manifest));
    await expect(cms.manifest()).resolves.toMatchObject({ count: manifest.count });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(String(url)).toBe('https://cms.example.com/api/headless/v1/manifest');
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer secret');
  });

  it('requests entries by id, comma-separated, and refuses more than 100', async () => {
    const { cms, fetchMock } = client(async () => json({ schema_version: 1, items: [], missing: [] }));
    await cms.entries(['page:3', 'page:4']);
    expect(new URL(String(fetchMock.mock.calls[0]![0])).searchParams.get('ids')).toBe('page:3,page:4');
    await expect(cms.entries(Array.from({ length: 101 }, (_, i) => `page:${i}`))).rejects.toThrow(/1 to 100 ids/);
    await expect(cms.entries([])).rejects.toThrow(/1 to 100 ids/);
  });

  it('retries 5xx with exponential backoff, then succeeds', async () => {
    let calls = 0;
    const { cms, sleep, onRetry } = client(async () =>
      ++calls < 3 ? json({ error: { code: 'unavailable', message: 'down' } }, 503) : json(manifest),
    );
    await expect(cms.manifest()).resolves.toBeTruthy();
    expect(calls).toBe(3);
    expect(sleep.mock.calls.map(([ms]) => ms)).toEqual([1000, 2000]);
    expect(onRetry.mock.calls[0]![0]).toMatch(/HTTP 503 \(unavailable: down\); retrying in 1000 ms \(attempt 2 of 4\)/);
  });

  it('retries network errors and gives up after the last attempt', async () => {
    const { cms, fetchMock } = client(async () => {
      throw new TypeError('fetch failed', { cause: new Error('ECONNREFUSED') });
    });
    await expect(cms.manifest()).rejects.toThrow(/network error \(fetch failed: ECONNREFUSED\)/);
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it('does not retry 4xx and surfaces the contract error body', async () => {
    const { cms, fetchMock } = client(async () => json({ error: { code: 'unauthorized', message: 'Invalid token' } }, 401));
    const error = await cms.manifest().catch((caught: unknown) => caught);
    expect(error).toBeInstanceOf(CmsError);
    expect(error).toMatchObject({ status: 401, code: 'unauthorized', retryable: false });
    expect((error as Error).message).toBe('CMS GET manifest failed: HTTP 401 (unauthorized: Invalid token)');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('times out a hanging request and retries it', async () => {
    const hang = (_url: URL, init: RequestInit) =>
      new Promise<Response>((_resolve, reject) => {
        init.signal!.addEventListener('abort', () => reject(init.signal!.reason));
      });
    const { cms, fetchMock } = client(hang, { timeoutMs: 20, attempts: 2 });
    await expect(cms.manifest()).rejects.toThrow('CMS GET manifest timed out after 20 ms');
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('fails on malformed JSON without retrying', async () => {
    const { cms, fetchMock } = client(async () => json('{"schema_version": 1, "entries": ['));
    await expect(cms.manifest()).rejects.toThrow(/malformed JSON/);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('refuses an unknown schema version', async () => {
    const { cms } = client(async () => json({ ...manifest, schema_version: 2 }));
    await expect(cms.manifest()).rejects.toThrow(/schema_version 2, but this frontend only knows version 1/);
  });

  it('reports schema mismatches with the failing path', async () => {
    const broken = structuredClone(manifest);
    broken.entries[0]!.hash = 'not-a-hash';
    const { cms } = client(async () => json(broken));
    await expect(cms.manifest()).rejects.toThrow(/does not match the contract:[\s\S]*entries\[0\]\.hash/);
  });
});
