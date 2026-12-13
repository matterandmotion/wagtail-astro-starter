import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { startMockCms } from '../scripts/mock-cms.mjs';
import {
  deadLetterAlert,
  deliverBatch,
  deliverSubmission,
  handleDeadLetters,
  retryDelaySeconds,
} from '../src/lib/forms/consumer.ts';
import type { MailMessage } from '../src/lib/forms/mailer.ts';
import { submissionBody, type FormSubmissionMessage } from '../src/lib/forms/message.ts';
import { signSubmission } from '../src/lib/forms/signature.ts';

const submission = (overrides: Partial<FormSubmissionMessage> = {}): FormSubmissionMessage => ({
  submission_id: '00000000-0000-4000-8000-000000000000',
  form_id: 7,
  submitted_at: '2026-12-14T10:00:00Z',
  data: { email: 'a@example.com' },
  ...overrides,
});

type FetchArgs = Parameters<typeof fetch>;
const reply = (status: number, body: unknown = {}) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

/** A queue batch whose ack/retry calls are recorded per message. */
function batch(bodies: unknown[], { attempts = 1, queue = 'site-forms' } = {}) {
  const outcomes: { id: string; action: 'ack' | 'retry'; delaySeconds?: number | undefined }[] = [];
  const all: { action: string; delaySeconds?: number | undefined }[] = [];
  const messages = bodies.map((body, index) => ({
    id: `m${index}`,
    timestamp: new Date(),
    body,
    attempts,
    ack: () => outcomes.push({ id: `m${index}`, action: 'ack' }),
    retry: (options?: { delaySeconds?: number }) => outcomes.push({ id: `m${index}`, action: 'retry', delaySeconds: options?.delaySeconds }),
  }));
  const value = {
    queue,
    messages,
    metadata: { metrics: { backlogCount: 0, backlogBytes: 0 } },
    ackAll: () => all.push({ action: 'ackAll' }),
    retryAll: (options?: { delaySeconds?: number }) => all.push({ action: 'retryAll', delaySeconds: options?.delaySeconds }),
  };
  return { batch: value as unknown as MessageBatch<unknown>, outcomes, all };
}

let logs: ReturnType<typeof vi.spyOn>[];
beforeEach(() => {
  logs = (['info', 'warn', 'error'] as const).map((level) => vi.spyOn(console, level).mockImplementation(() => {}));
});
afterEach(() => {
  for (const log of logs) log.mockRestore();
});

describe('signSubmission', () => {
  it('matches the shared test vector', async () => {
    const body = '{"submission_id":"00000000-0000-4000-8000-000000000000","submitted_at":"2026-12-14T10:00:00Z","data":{"email":"a@example.com"}}';
    expect(submissionBody(submission())).toBe(body);
    expect(await signSubmission('test-secret', 1765700000, body)).toBe(
      'sha256=b2e7e07e584adab6caf850fbfa312b86decfaef25d41cc7118b11ee2317d9c08',
    );
  });
});

describe('retryDelaySeconds', () => {
  it('backs off from a minute to an hour, about 7 hours over 12 retries', () => {
    expect([1, 2, 3, 4, 5, 6, 7, 8, 12].map(retryDelaySeconds)).toEqual([60, 120, 240, 480, 960, 1920, 3600, 3600, 3600]);
    const total = Array.from({ length: 12 }, (_, i) => retryDelaySeconds(i + 1)).reduce((a, b) => a + b, 0);
    expect(total / 3600).toBeCloseTo(7.05, 1);
  });
});

describe('deliverSubmission', () => {
  const options = { cmsUrl: 'https://cms.example.com/', signingSecret: 'test-secret', now: () => 1765700000_123 };

  it('posts the exact signed body with a fresh timestamp', async () => {
    const fetch = vi.fn(async (..._args: FetchArgs) => reply(201, { status: 'stored' }));
    expect(await deliverSubmission(submission(), { ...options, fetch })).toEqual({ kind: 'delivered', status: 201, detail: 'HTTP 201 stored' });
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe('https://cms.example.com/api/headless/v1/forms/7/submissions');
    expect(init!.method).toBe('POST');
    expect(init!.body).toBe(submissionBody(submission()));
    expect(init!.headers).toEqual({
      'Content-Type': 'application/json',
      'X-Headless-Timestamp': '1765700000',
      'X-Headless-Signature': 'sha256=b2e7e07e584adab6caf850fbfa312b86decfaef25d41cc7118b11ee2317d9c08',
    });

    // Each attempt is signed with the time of that attempt.
    await deliverSubmission(submission(), { ...options, fetch, now: () => 1765700042_000 });
    const headers = fetch.mock.calls[1]![1]!.headers as Record<string, string>;
    expect(headers['X-Headless-Timestamp']).toBe('1765700042');
    expect(headers['X-Headless-Signature']).toBe(await signSubmission('test-secret', 1765700042, submissionBody(submission())));
  });

  it.each([
    [200, { status: 'duplicate' }, 'delivered'],
    [400, { error: { code: 'invalid_data' } }, 'permanent'],
    [404, { error: { code: 'form_not_found' } }, 'permanent'],
    [401, { error: { code: 'bad_signature' } }, 'retry'],
    [500, {}, 'retry'],
    [503, {}, 'retry'],
    [429, {}, 'retry'],
  ])('treats HTTP %i as %s', async (status, body, kind) => {
    const outcome = await deliverSubmission(submission(), { ...options, fetch: async () => reply(status, body) });
    expect(outcome.kind).toBe(kind);
  });

  it('retries network failures and timeouts', async () => {
    const network = await deliverSubmission(submission(), {
      ...options,
      fetch: async () => {
        throw new TypeError('fetch failed');
      },
    });
    expect(network).toMatchObject({ kind: 'retry', detail: expect.stringContaining('network error') });
    const slow = await deliverSubmission(submission(), {
      ...options,
      timeoutMs: 10,
      fetch: (_url, init) => new Promise((_, reject) => init!.signal!.addEventListener('abort', () => reject(init!.signal!.reason))),
    });
    expect(slow).toEqual({ kind: 'retry', detail: 'timed out' });
  });
});

describe('deliverBatch', () => {
  it('acks delivered and permanent failures and retries the rest with backoff, each on its own', async () => {
    const statuses: Record<string, number> = { '1': 201, '2': 400, '3': 503, '4': 404, '5': 200 };
    const fetch = vi.fn(async (url: FetchArgs[0], init?: RequestInit) => {
      const id = JSON.parse(String(init!.body)).submission_id.slice(-1);
      expect(String(url)).toContain('/forms/7/submissions');
      return reply(statuses[id]!);
    });
    const ids = ['1', '2', '3', '4', '5'].map((n) => `00000000-0000-4000-8000-00000000000${n}`);
    const { batch: value, outcomes } = batch(
      ids.map((submission_id) => submission({ submission_id })),
      { attempts: 3 },
    );
    await deliverBatch(value, { cmsUrl: 'https://cms.example.com', signingSecret: 's', fetch });
    expect(outcomes).toEqual([
      { id: 'm0', action: 'ack' },
      { id: 'm1', action: 'ack' },
      { id: 'm2', action: 'retry', delaySeconds: 240 },
      { id: 'm3', action: 'ack' },
      { id: 'm4', action: 'ack' },
    ]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.delivery_permanent_failure', detail: 'HTTP 400' }));
  });

  it('acks and logs a malformed message instead of retrying it forever', async () => {
    const fetch = vi.fn();
    const { batch: value, outcomes } = batch([{ nope: true }]);
    await deliverBatch(value, { cmsUrl: 'https://cms.example.com', signingSecret: 's', fetch });
    expect(outcomes).toEqual([{ id: 'm0', action: 'ack' }]);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('dead letters', () => {
  const mailer = (fail = false) => {
    const sent: MailMessage[] = [];
    return {
      sent,
      send: vi.fn(async (message: MailMessage) => {
        if (fail) throw new Error('E_DELIVERY_FAILED');
        sent.push(message);
        return 'id';
      }),
    };
  };

  it('logs every submission and sends one alert per batch', async () => {
    const mail = mailer();
    const { batch: value, all } = batch([submission(), submission({ submission_id: '00000000-0000-4000-8000-000000000009' })], { queue: 'site-forms-dlq' });
    await handleDeadLetters(value, { mailer: mail, from: 'forms@example.com', alertTo: 'ops@example.com', cmsUrl: 'https://cms.example.com' });
    expect(mail.sent).toHaveLength(1);
    expect(mail.sent[0]).toMatchObject({ from: 'forms@example.com', to: ['ops@example.com'], subject: 'Form submissions not stored (https://cms.example.com)' });
    expect(mail.sent[0]!.text).toContain('2 form submissions could not be stored');
    expect(mail.sent[0]!.text).toContain('00000000-0000-4000-8000-000000000009');
    expect(all).toEqual([{ action: 'ackAll' }]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.dead_letter', count: 2 }));
  });

  it('only logs when no alert address is set', async () => {
    const mail = mailer();
    const { batch: value, all } = batch([submission()]);
    await handleDeadLetters(value, { mailer: mail, from: 'forms@example.com', alertTo: '', cmsUrl: 'https://cms.example.com' });
    expect(mail.send).not.toHaveBeenCalled();
    expect(all).toEqual([{ action: 'ackAll' }]);
  });

  it('retries the batch when the alert cannot be sent', async () => {
    const { batch: value, all } = batch([submission()]);
    await handleDeadLetters(value, { mailer: mailer(true), from: 'forms@example.com', alertTo: 'ops@example.com', cmsUrl: 'https://cms.example.com' });
    expect(all).toEqual([{ action: 'retryAll', delaySeconds: 300 }]);
  });

  it('words a single submission in the singular', () => {
    expect(deadLetterAlert([submission()], 'https://cms.example.com').text).toMatch(/^1 form submission could not/);
  });
});

describe('delivery to the mock CMS (signature checked like the backend)', () => {
  let mock: Awaited<ReturnType<typeof startMockCms>>;
  beforeAll(async () => {
    mock = await startMockCms({ signingSecret: 'shared-secret' });
  });
  afterAll(() => mock.close());

  it('is stored once, then reported as a duplicate', async () => {
    const options = { cmsUrl: mock.url, signingSecret: 'shared-secret' };
    expect(await deliverSubmission(submission(), options)).toMatchObject({ kind: 'delivered', status: 201 });
    expect(await deliverSubmission(submission(), options)).toMatchObject({ kind: 'delivered', status: 200 });
  });

  it('is retried with the wrong secret and dropped for an unknown form', async () => {
    expect(await deliverSubmission(submission(), { cmsUrl: mock.url, signingSecret: 'wrong' })).toMatchObject({ kind: 'retry', detail: 'HTTP 401 bad_signature' });
    expect(await deliverSubmission(submission({ form_id: 4 }), { cmsUrl: mock.url, signingSecret: 'shared-secret' })).toMatchObject({
      kind: 'permanent',
      status: 404,
    });
  });
});
