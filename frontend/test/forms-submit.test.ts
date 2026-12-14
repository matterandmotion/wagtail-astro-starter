import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Entry, EntryOf } from '../src/lib/cms/schemas.ts';
import { HONEYPOT_FIELD, TURNSTILE_FIELD } from '../src/lib/forms/fields.ts';
import { notificationEmail, type MailMessage } from '../src/lib/forms/mailer.ts';
import { formSubmissionMessageSchema, type FormSubmissionMessage } from '../src/lib/forms/message.ts';
import { buildFormRegistry, serializeFormRegistry } from '../src/lib/forms/registry.ts';
import { handleFormPost, methodNotAllowed, type FormEndpointDeps } from '../src/lib/forms/submit.ts';
import { SITEVERIFY_URL, verifyTurnstile } from '../src/lib/forms/turnstile.ts';
import { fixtureEntries, fixtureEntry } from './helpers.ts';

const SUBMISSION_ID = '6f1c9b0e-4d0e-4a53-9a43-1c2f1b7f0d11';
const registry = buildFormRegistry(fixtureEntries());

const VALID = {
  your_name: 'Ada Lovelace',
  email: 'ada@example.com',
  budget: 'Small',
  message: 'Hello\nthere',
  services: ['Interiors', 'Furniture'],
  newsletter: 'on',
  [TURNSTILE_FIELD]: 'token-123',
};

function setup(overrides: Partial<FormEndpointDeps> = {}) {
  const sent: FormSubmissionMessage[] = [];
  const mails: MailMessage[] = [];
  const pending: Promise<unknown>[] = [];
  const deps: FormEndpointDeps = {
    registry,
    queue: {
      send: vi.fn(async (message: FormSubmissionMessage) => {
        sent.push(message);
        return { metadata: { metrics: { backlogCount: 1, backlogBytes: 1 } } };
      }),
    },
    mailer: {
      send: vi.fn(async (message: MailMessage) => {
        mails.push(message);
        return 'message-id';
      }),
    },
    fromEmail: 'forms@example.com',
    turnstileSecret: 'turnstile-secret',
    waitUntil: (promise) => pending.push(promise),
    verify: vi.fn(async () => ({ ok: true as const })),
    newId: () => SUBMISSION_ID,
    now: () => new Date('2026-12-14T10:00:00.456Z'),
    ...overrides,
  };
  return { deps, sent, mails, settle: () => Promise.all(pending) };
}

function formBody(values: Record<string, string | string[]>): URLSearchParams {
  const body = new URLSearchParams();
  for (const [name, value] of Object.entries(values)) {
    for (const item of Array.isArray(value) ? value : [value]) body.append(name, item);
  }
  return body;
}

function post(values: Record<string, string | string[]>, { json = false, headers = {} as Record<string, string> } = {}) {
  return new Request('https://www.example.com/api/forms/7/', {
    method: 'POST',
    body: formBody(values),
    headers: { 'CF-Connecting-IP': '203.0.113.7', ...(json ? { Accept: 'application/json' } : {}), ...headers },
  });
}

let logs: ReturnType<typeof vi.spyOn>[];
beforeEach(() => {
  logs = (['info', 'warn', 'error'] as const).map((level) => vi.spyOn(console, level).mockImplementation(() => {}));
});
afterEach(() => {
  for (const log of logs) log.mockRestore();
});

describe('form registry', () => {
  it('has every form page by id, with what the Worker needs and nothing else', () => {
    expect(Object.keys(registry)).toEqual(['7']);
    const form = registry['7']!;
    expect(form).toMatchObject({ id: 7, title: 'Contact', path: '/contact/', notification: { to: ['hello@example.com'] } });
    expect(form.fields[0]).toEqual({ name: 'your_name', label: 'Your name', type: 'singleline', required: true, choices: [] });
    expect(serializeFormRegistry(registry)).not.toContain('help_text');
  });

  it('leaves out a form without fields: its page renders no form to submit', () => {
    const empty = fixtureEntry('page:7') as EntryOf<'pages.FormPage'>;
    empty.data.form.fields = [];
    expect(buildFormRegistry([empty])).toEqual({});
  });

  it('fails when two pages claim the same form id', () => {
    const copy = { ...fixtureEntry('page:7'), id: 'page:8', path: '/contact-2/' } as Entry;
    expect(() => buildFormRegistry([fixtureEntry('page:7'), copy])).toThrow('Form id 7 is used by both /contact/ and /contact-2/');
  });
});

describe('handleFormPost', () => {
  it('queues a valid submission, then emails it after responding', async () => {
    const { deps, sent, mails, settle } = setup();
    const response = await handleFormPost(post(VALID, { json: true }), '7', deps);
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ ok: true });
    expect(response.headers.get('cache-control')).toBe('no-store');

    expect(sent).toEqual([
      {
        submission_id: SUBMISSION_ID,
        form_id: 7,
        submitted_at: '2026-12-14T10:00:00Z',
        data: {
          your_name: 'Ada Lovelace',
          email: 'ada@example.com',
          phone: '',
          website: '',
          topic: '',
          services: ['Interiors', 'Furniture'],
          rooms: [],
          budget: 'Small',
          start: '',
          call_at: '',
          message: 'Hello\nthere',
          newsletter: true,
          source: '',
        },
      },
    ]);
    expect(formSubmissionMessageSchema.safeParse(sent[0]).success).toBe(true);
    expect(deps.queue.send).toHaveBeenCalledWith(sent[0], { contentType: 'json' });

    await settle();
    expect(mails).toHaveLength(1);
    expect(mails[0]).toMatchObject({
      from: 'forms@example.com',
      to: ['hello@example.com'],
      subject: 'New enquiry from the website',
      replyTo: 'ada@example.com',
    });
    expect(mails[0]!.text).toContain('Your name:\nAda Lovelace\n');
    expect(mails[0]!.text).toContain('Services:\nInteriors, Furniture\n');
    expect(mails[0]!.text).toContain('Send me the newsletter:\nYes\n');
    expect(mails[0]!.text).toContain('Phone:\n—\n');
    expect(mails[0]!.text).toContain('Form: Contact (https://www.example.com/contact/)');
    expect(mails[0]!.text).toContain(`Submission id: ${SUBMISSION_ID}`);
  });

  it('verifies Turnstile with the token, the visitor IP and the submission id as idempotency key', async () => {
    const { deps } = setup();
    await handleFormPost(post(VALID), '7', deps);
    expect(deps.verify).toHaveBeenCalledWith({
      secret: 'turnstile-secret',
      token: 'token-123',
      remoteIp: '203.0.113.7',
      idempotencyKey: SUBMISSION_ID,
    });
  });

  it('sends browsers without JS back to the form with 303', async () => {
    const { deps } = setup();
    const ok = await handleFormPost(post(VALID), '7', deps);
    expect(ok.status).toBe(303);
    expect(ok.headers.get('location')).toBe('/contact/#form-success');
    const bad = await handleFormPost(post({ ...VALID, email: 'nope' }), '7', deps);
    expect(bad.status).toBe(303);
    expect(bad.headers.get('location')).toBe('/contact/#form-error');
  });

  it('answers 404 for unknown forms', async () => {
    const { deps } = setup();
    for (const id of ['99', '0', '07', 'abc', undefined]) {
      const response = await handleFormPost(post(VALID, { json: true }), id, deps);
      expect(response.status).toBe(404);
      expect(await response.json()).toMatchObject({ error: { code: 'form_not_found' } });
    }
    expect((await handleFormPost(post(VALID), '99', deps)).status).toBe(404);
  });

  it('pretends success when the honeypot is filled, and keeps nothing', async () => {
    const { deps, sent, mails, settle } = setup();
    const response = await handleFormPost(post({ ...VALID, [HONEYPOT_FIELD]: 'spam' }, { json: true }), '7', deps);
    expect(response.status).toBe(200);
    await settle();
    expect(sent).toEqual([]);
    expect(mails).toEqual([]);
    expect(deps.verify).not.toHaveBeenCalled();
  });

  it('rejects a failed Turnstile check with 403 and an unreachable one with 503', async () => {
    const rejected = setup({ verify: async () => ({ ok: false, reason: 'rejected', errorCodes: ['timeout-or-duplicate'] }) });
    const response = await handleFormPost(post(VALID, { json: true }), '7', rejected.deps);
    expect(response.status).toBe(403);
    expect(await response.json()).toMatchObject({ error: { code: 'turnstile_failed' } });
    expect(rejected.sent).toEqual([]);

    const down = setup({ verify: async () => ({ ok: false, reason: 'unavailable', errorCodes: ['http-503'] }) });
    expect((await handleFormPost(post(VALID, { json: true }), '7', down.deps)).status).toBe(503);
    expect(down.sent).toEqual([]);
  });

  it('fails closed without a Turnstile secret', async () => {
    const { deps, sent } = setup({ turnstileSecret: undefined });
    const response = await handleFormPost(post(VALID, { json: true }), '7', deps);
    expect(response.status).toBe(500);
    expect(sent).toEqual([]);
  });

  it('answers 400 with the invalid fields, after Turnstile', async () => {
    const { deps, sent } = setup();
    const response = await handleFormPost(post({ ...VALID, email: 'nope', budget: 'Huge', your_name: '' }, { json: true }), '7', deps);
    expect(response.status).toBe(400);
    expect(await response.json()).toEqual({
      error: {
        code: 'invalid_data',
        message: 'Some fields are not valid.',
        fields: {
          your_name: ['This field is required.'],
          email: ['Enter a valid email address.'],
          budget: ['Select a valid choice.'],
        },
      },
    });
    expect(sent).toEqual([]);
  });

  it('asks the visitor to retry when the queue fails, and sends no email', async () => {
    const { deps, mails, settle } = setup({
      queue: {
        send: async () => {
          throw new Error('Queue unavailable');
        },
      },
    });
    const response = await handleFormPost(post(VALID, { json: true }), '7', deps);
    expect(response.status).toBe(503);
    await settle();
    expect(mails).toEqual([]);
  });

  it('still succeeds when the email fails: the submission is queued', async () => {
    const { deps, sent, settle } = setup({
      mailer: {
        send: async () => {
          throw Object.assign(new Error('rate limited'), { code: 'E_RATE_LIMIT_EXCEEDED' });
        },
      },
    });
    const response = await handleFormPost(post(VALID, { json: true }), '7', deps);
    expect(response.status).toBe(200);
    expect(sent).toHaveLength(1);
    await settle();
    expect(console.error).toHaveBeenCalledWith(expect.objectContaining({ event: 'forms.email_failed', error: 'E_RATE_LIMIT_EXCEEDED: rate limited' }));
  });

  it('skips the email without FORMS_FROM_EMAIL but keeps the submission', async () => {
    const { deps, sent, mails, settle } = setup({ fromEmail: undefined });
    expect((await handleFormPost(post(VALID, { json: true }), '7', deps)).status).toBe(200);
    await settle();
    expect(sent).toHaveLength(1);
    expect(mails).toEqual([]);
  });

  it('turns body problems into 413 and 415', async () => {
    const { deps } = setup();
    const big = post({ message: 'x'.repeat(70_000) }, { json: true });
    expect((await handleFormPost(big, '7', deps)).status).toBe(413);
    const text = new Request('https://www.example.com/api/forms/7/', { method: 'POST', body: 'hi', headers: { 'Content-Type': 'text/plain', Accept: 'application/json' } });
    expect((await handleFormPost(text, '7', deps)).status).toBe(415);
  });

  it('answers 405 to other methods', async () => {
    const response = methodNotAllowed(new Request('https://www.example.com/api/forms/7/'));
    expect(response.status).toBe(405);
    expect(response.headers.get('allow')).toBe('POST');
  });
});

describe('notificationEmail', () => {
  const form = registry['7']!;
  const context = { from: 'forms@example.com', pageUrl: 'https://www.example.com/contact/', submissionId: SUBMISSION_ID, submittedAt: '2026-12-14T10:00:00Z' };

  it('keeps header values on one line', () => {
    const email = notificationEmail(
      { ...form, notification: { ...form.notification, subject: 'Hi\r\nBcc: x@example.com' } },
      { email: 'a@example.com' },
      context,
    );
    expect(email?.subject).toBe('Hi Bcc: x@example.com');
  });

  it('falls back to a subject from the form title and has no Reply-To without an email', () => {
    const email = notificationEmail({ ...form, notification: { ...form.notification, subject: '' } }, { email: '' }, context);
    expect(email?.subject).toBe('New submission: Contact');
    expect(email?.replyTo).toBeUndefined();
  });

  it('is skipped for forms without recipients', () => {
    expect(notificationEmail({ ...form, notification: { to: [], subject: 'x' } }, {}, context)).toBeNull();
  });
});

describe('verifyTurnstile', () => {
  const options = { secret: 's3cret', token: 'tok', remoteIp: '203.0.113.7', idempotencyKey: SUBMISSION_ID };
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

  it('posts the secret, token, remote IP and idempotency key to Siteverify', async () => {
    const fetch = vi.fn(async (..._args: Parameters<typeof globalThis.fetch>) => json({ success: true }));
    expect(await verifyTurnstile({ ...options, fetch })).toEqual({ ok: true });
    const [url, init] = fetch.mock.calls[0]!;
    expect(url).toBe(SITEVERIFY_URL);
    expect(Object.fromEntries(init!.body as URLSearchParams)).toEqual({
      secret: 's3cret',
      response: 'tok',
      remoteip: '203.0.113.7',
      idempotency_key: SUBMISSION_ID,
    });
  });

  it('rejects without asking when the token is missing or too long', async () => {
    const fetch = vi.fn();
    expect(await verifyTurnstile({ ...options, token: undefined, fetch })).toMatchObject({ ok: false, reason: 'missing' });
    expect(await verifyTurnstile({ ...options, token: 'x'.repeat(2049), fetch })).toMatchObject({ ok: false, reason: 'rejected' });
    expect(fetch).not.toHaveBeenCalled();
  });

  it('rejects a token Siteverify refuses, without retrying', async () => {
    const fetch = vi.fn(async () => json({ success: false, 'error-codes': ['timeout-or-duplicate'] }));
    expect(await verifyTurnstile({ ...options, fetch })).toEqual({ ok: false, reason: 'rejected', errorCodes: ['timeout-or-duplicate'] });
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('retries internal errors, 5xx and network failures with the same idempotency key', async () => {
    const fetch = vi
      .fn<(...args: Parameters<typeof globalThis.fetch>) => Promise<Response>>()
      .mockRejectedValueOnce(new TypeError('fetch failed'))
      .mockResolvedValueOnce(json({ success: true }));
    expect(await verifyTurnstile({ ...options, fetch })).toEqual({ ok: true });
    const keys = fetch.mock.calls.map(([, init]) => (init!.body as URLSearchParams).get('idempotency_key'));
    expect(keys).toEqual([SUBMISSION_ID, SUBMISSION_ID]);

    const internal = vi.fn(async () => json({ success: false, 'error-codes': ['internal-error'] }));
    expect(await verifyTurnstile({ ...options, fetch: internal })).toEqual({ ok: false, reason: 'unavailable', errorCodes: ['internal-error'] });
    expect(internal).toHaveBeenCalledTimes(2);

    const down = vi.fn(async () => json({}, 503));
    expect(await verifyTurnstile({ ...options, fetch: down })).toEqual({ ok: false, reason: 'unavailable', errorCodes: ['http-503'] });
  });
});
