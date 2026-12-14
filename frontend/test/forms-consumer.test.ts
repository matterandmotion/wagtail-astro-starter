import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';
import { startMockCms } from '../scripts/mock-cms.mjs';
import {
  deadLetterAlert,
  deadLetterKey,
  deadLetterRetryDelaySeconds,
  deliverBatch,
  deliverSubmission,
  handleDeadLetters,
  retryDelaySeconds,
  type DeadLetter,
} from '../src/lib/forms/consumer.ts';
import type { MailMessage } from '../src/lib/forms/mailer.ts';
import { submissionBody, type FormSubmissionMessage } from '../src/lib/forms/message.ts';
import { DEAD_LETTER_MAX_RETRIES, FORMS_MAX_RETRIES } from '../src/lib/forms/queues.ts';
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
    timestamp: new Date('2026-12-14T10:05:00Z'),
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
    const total = Array.from({ length: FORMS_MAX_RETRIES }, (_, i) => retryDelaySeconds(i + 1)).reduce((a, b) => a + b, 0);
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

/** A dead letter queue producer that records what is sent; `fail` makes sending throw. */
function deadLetterQueue(fail = false) {
  const sent: DeadLetter[] = [];
  return {
    sent,
    send: vi.fn(async (body: DeadLetter) => {
      if (fail) throw new Error('queue unavailable');
      sent.push(body);
    }),
  };
}

describe('deliverBatch', () => {
  it('acks deliveries, dead-letters permanent failures and retries the rest with backoff, each on its own', async () => {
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
    const deadLetters = deadLetterQueue();
    await deliverBatch(value, { cmsUrl: 'https://cms.example.com', signingSecret: 's', fetch, deadLetters });
    expect(outcomes).toEqual([
      { id: 'm0', action: 'ack' },
      { id: 'm1', action: 'ack' },
      { id: 'm2', action: 'retry', delaySeconds: 240 },
      { id: 'm3', action: 'ack' },
      { id: 'm4', action: 'ack' },
    ]);
    // The submissions the backend will never accept are kept, with the reason.
    expect(deadLetters.sent).toEqual([
      { ...submission({ submission_id: ids[1] }), delivery_failure: 'HTTP 400' },
      { ...submission({ submission_id: ids[3] }), delivery_failure: 'HTTP 404' },
    ]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.delivery_permanent_failure', detail: 'HTTP 400' }));
  });

  it('dead-letters a malformed message instead of retrying it forever', async () => {
    const fetch = vi.fn();
    const deadLetters = deadLetterQueue();
    const { batch: value, outcomes } = batch([{ nope: true }, 'text']);
    await deliverBatch(value, { cmsUrl: 'https://cms.example.com', signingSecret: 's', fetch, deadLetters });
    expect(outcomes).toEqual([
      { id: 'm0', action: 'ack' },
      { id: 'm1', action: 'ack' },
    ]);
    expect(deadLetters.sent).toEqual([
      { nope: true, delivery_failure: 'malformed message' },
      { body: 'text', delivery_failure: 'malformed message' },
    ]);
    expect(fetch).not.toHaveBeenCalled();
  });

  it('retries a permanent failure when the dead letter queue cannot take it', async () => {
    const { batch: value, outcomes } = batch([submission()], { attempts: 2 });
    await deliverBatch(value, {
      cmsUrl: 'https://cms.example.com',
      signingSecret: 's',
      fetch: async () => reply(400, { error: { code: 'invalid_payload' } }),
      deadLetters: deadLetterQueue(true),
    });
    expect(outcomes).toEqual([{ id: 'm0', action: 'retry', delaySeconds: 120 }]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.dead_letter_send_failed' }));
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
  /** An R2 bucket that records puts; `fail` makes them throw. */
  const bucket = (fail = false) => {
    const objects = new Map<string, string>();
    return {
      objects,
      put: vi.fn(async (key: string, value: string) => {
        if (fail) throw new Error('R2 unavailable');
        objects.set(key, value);
        return null;
      }),
    };
  };
  const options = (overrides: Partial<Parameters<typeof handleDeadLetters>[1]> = {}) => ({
    mailer: mailer(),
    from: 'forms@example.com',
    alertTo: 'ops@example.com',
    cmsUrl: 'https://cms.example.com',
    archive: bucket() as unknown as Pick<R2Bucket, 'put'>,
    ...overrides,
  });
  const KEY = 'form-dead-letters/2026-12-14/00000000-0000-4000-8000-000000000000.json';

  it('keeps every submission in R2, logs it and sends one alert per batch', async () => {
    const mail = mailer();
    const archive = bucket();
    const second = submission({ submission_id: '00000000-0000-4000-8000-000000000009' });
    const { batch: value, outcomes } = batch([submission(), second], { queue: 'site-forms-dlq' });
    await handleDeadLetters(value, options({ mailer: mail, archive: archive as unknown as Pick<R2Bucket, 'put'> }));
    expect(JSON.parse(archive.objects.get(KEY)!)).toEqual(submission());
    expect(archive.objects.has('form-dead-letters/2026-12-14/00000000-0000-4000-8000-000000000009.json')).toBe(true);
    expect(mail.sent).toHaveLength(1);
    expect(mail.sent[0]).toMatchObject({ from: 'forms@example.com', to: ['ops@example.com'], subject: 'Form submissions not stored (https://cms.example.com)' });
    expect(mail.sent[0]!.text).toContain('2 form submissions could not be stored');
    expect(mail.sent[0]!.text).toContain(`R2 key: ${KEY}`);
    expect(mail.sent[0]!.text).toContain('00000000-0000-4000-8000-000000000009');
    expect(outcomes).toEqual([
      { id: 'm0', action: 'ack' },
      { id: 'm1', action: 'ack' },
    ]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.dead_letter', count: 2 }));
  });

  it('keeps the submission in R2 and logs when no alert address is set', async () => {
    const mail = mailer();
    const archive = bucket();
    const { batch: value, outcomes } = batch([submission()]);
    await handleDeadLetters(value, options({ mailer: mail, alertTo: '', archive: archive as unknown as Pick<R2Bucket, 'put'> }));
    expect(mail.send).not.toHaveBeenCalled();
    expect(archive.objects.has(KEY)).toBe(true);
    expect(outcomes).toEqual([{ id: 'm0', action: 'ack' }]);
  });

  it('retries with a growing delay when the alert cannot be sent', async () => {
    const { batch: value, outcomes } = batch([submission()], { attempts: 3 });
    await handleDeadLetters(value, options({ mailer: mailer(true) }));
    expect(outcomes).toEqual([{ id: 'm0', action: 'retry', delaySeconds: 1200 }]);
  });

  it('retries when there is no alert address and R2 fails, so the submission is not lost', async () => {
    const { batch: value, outcomes } = batch([submission()]);
    await handleDeadLetters(value, options({ alertTo: '', archive: bucket(true) as unknown as Pick<R2Bucket, 'put'> }));
    expect(outcomes).toEqual([{ id: 'm0', action: 'retry', delaySeconds: 300 }]);
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.dead_letter_archive_failed', key: KEY }));
  });

  it('acks with the alert sent even if R2 failed: someone has the data', async () => {
    const mail = mailer();
    const { batch: value, outcomes } = batch([submission()]);
    await handleDeadLetters(value, options({ mailer: mail, archive: bucket(true) as unknown as Pick<R2Bucket, 'put'> }));
    expect(mail.sent[0]!.text).toContain('R2 key: (could not be stored in R2)');
    expect(outcomes).toEqual([{ id: 'm0', action: 'ack' }]);
  });

  it('gives up loudly only on the last delivery, with the submission still in R2', async () => {
    const { batch: value, outcomes } = batch([submission()], { attempts: DEAD_LETTER_MAX_RETRIES + 1 });
    await handleDeadLetters(value, options({ mailer: mailer(true) }));
    expect(outcomes).toEqual([{ id: 'm0', action: 'ack' }]);
    expect(console.error).toHaveBeenCalledWith(
      expect.objectContaining({ event: 'forms.dead_letter_given_up', archived_as: KEY, body: submission() }),
    );
  });

  it('backs off from 5 minutes to 12 hours, about 2 days in all', () => {
    expect([1, 2, 3, 8, 9, 10].map(deadLetterRetryDelaySeconds)).toEqual([300, 600, 1200, 38_400, 43_200, 43_200]);
    const total = Array.from({ length: DEAD_LETTER_MAX_RETRIES }, (_, i) => deadLetterRetryDelaySeconds(i + 1)).reduce((a, b) => a + b, 0);
    expect(total / 86_400).toBeCloseTo(1.9, 1);
  });

  it('keys each dead letter by day and submission id, or message id for a malformed one', () => {
    const timestamp = new Date('2026-12-14T23:59:00Z');
    expect(deadLetterKey({ id: 'm1', timestamp, body: submission() })).toBe(KEY);
    expect(deadLetterKey({ id: 'm1', timestamp, body: { submission_id: '../../media/x' } })).toBe('form-dead-letters/2026-12-14/m1.json');
  });

  it('words a single submission in the singular', () => {
    expect(deadLetterAlert([{ body: submission(), archivedAs: KEY }], 'https://cms.example.com').text).toMatch(/^1 form submission could not/);
  });

  it('says that R2 deletes the archived copies after 30 days', () => {
    const { text } = deadLetterAlert([{ body: submission(), archivedAs: KEY }], 'https://cms.example.com');
    expect(text).toContain('under form-dead-letters/ for 30 days, after which a lifecycle rule deletes it;');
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

  it('is retried with the wrong secret and stored for review for an unknown form', async () => {
    expect(await deliverSubmission(submission(), { cmsUrl: mock.url, signingSecret: 'wrong' })).toMatchObject({ kind: 'retry', detail: 'HTTP 401 bad_signature' });
    const orphan = submission({ form_id: 4, submission_id: '00000000-0000-4000-8000-000000000004' });
    expect(await deliverSubmission(orphan, { cmsUrl: mock.url, signingSecret: 'shared-secret' })).toMatchObject({ kind: 'delivered', status: 201 });
  });
});
