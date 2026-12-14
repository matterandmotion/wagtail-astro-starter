// POST /api/forms/{id}/: a visitor submits a CMS form.
//
//   1. find the form in the build-generated registry
//   2. read the body (URL-encoded, multipart or JSON)
//   3. honeypot filled → answer as if it worked, keep nothing
//   4. Turnstile (Siteverify)
//   5. validate every field by its Wagtail type
//   6. put the submission on FORMS_QUEUE, the durable record that the queue
//      consumer delivers to Wagtail; if this fails nothing was sent, and the
//      visitor is asked to try again
//   7. send the notification email after responding (best effort, logged):
//      the submission is already safe in the queue, and a failed email must
//      not make the visitor resubmit and create a duplicate record
//
// Visitors never wait for the backend. Browsers without JS get a 303 back to
// the form page (#form-success / #form-error); `Accept: application/json`
// gets JSON (src/scripts/forms.ts).
import { HONEYPOT_FIELD, TURNSTILE_FIELD } from './fields.ts';
import { InputError, readFormInput } from './input.ts';
import { notificationEmail, type Mailer } from './mailer.ts';
import { contractDateTime, type FormSubmissionMessage } from './message.ts';
import type { FormDefinition, FormRegistry } from './registry.ts';
import { verifyTurnstile, type TurnstileResult } from './turnstile.ts';
import { validateSubmission } from './validate.ts';

/** Queue messages are limited to 128 KB including metadata. */
const MAX_MESSAGE_BYTES = 120_000;

export interface FormEndpointDeps {
  registry: FormRegistry;
  queue: Pick<Queue<FormSubmissionMessage>, 'send'>;
  mailer: Mailer;
  /** FORMS_FROM_EMAIL. */
  fromEmail: string | undefined;
  /** TURNSTILE_SECRET_KEY. */
  turnstileSecret: string | undefined;
  /** Keeps the email going after the response (ctx.waitUntil). */
  waitUntil(promise: Promise<unknown>): void;
  verify?: (options: Parameters<typeof verifyTurnstile>[0]) => Promise<TurnstileResult>;
  newId?: () => string;
  now?: () => Date;
}

const NO_STORE = {
  'Cache-Control': 'no-store',
  'X-Content-Type-Options': 'nosniff',
  'X-Robots-Tag': 'noindex',
};

interface Failure {
  status: number;
  code: string;
  message: string;
  fields?: Record<string, string[]>;
}

function wantsJson(request: Request): boolean {
  return (request.headers.get('Accept') ?? '').toLowerCase().includes('application/json');
}

function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), { status, headers: { ...NO_STORE, 'Content-Type': 'application/json', ...headers } });
}

function respond(request: Request, form: FormDefinition | undefined, failure: Failure | null): Response {
  if (wantsJson(request)) {
    if (!failure) return json(200, { ok: true });
    const { status, code, message, fields } = failure;
    return json(status, { error: { code, message, ...(fields ? { fields } : {}) } });
  }
  if (!form) {
    return new Response(`${failure?.message ?? 'Not found'}\n`, {
      status: failure?.status ?? 404,
      headers: { ...NO_STORE, 'Content-Type': 'text/plain; charset=utf-8' },
    });
  }
  return new Response(null, {
    status: 303,
    headers: { ...NO_STORE, Location: `${form.path}#${failure ? 'form-error' : 'form-success'}` },
  });
}

export function methodNotAllowed(request: Request): Response {
  const response = wantsJson(request)
    ? json(405, { error: { code: 'method_not_allowed', message: 'Submit forms with POST.' } })
    : new Response('Method Not Allowed\n', { status: 405, headers: { ...NO_STORE, 'Content-Type': 'text/plain; charset=utf-8' } });
  response.headers.set('Allow', 'POST');
  return response;
}

export async function handleFormPost(request: Request, formId: string | undefined, deps: FormEndpointDeps): Promise<Response> {
  const form = formId && /^[1-9][0-9]*$/.test(formId) ? deps.registry[formId] : undefined;
  if (!form) return respond(request, undefined, { status: 404, code: 'form_not_found', message: 'There is no such form.' });
  const fail = (failure: Failure) => respond(request, form, failure);

  let input;
  try {
    input = await readFormInput(request);
  } catch (error) {
    if (!(error instanceof InputError)) throw error;
    return fail({ status: error.status, code: error.code, message: error.message });
  }

  const submissionId = (deps.newId ?? (() => crypto.randomUUID()))();
  const log = { form_id: form.id, submission_id: submissionId };

  if (input.get(HONEYPOT_FIELD)?.some((value) => value.trim() !== '')) {
    console.warn({ event: 'forms.honeypot', ...log });
    return respond(request, form, null);
  }

  if (!deps.turnstileSecret) {
    console.error({ event: 'forms.misconfigured', ...log, message: 'TURNSTILE_SECRET_KEY is not set' });
    return fail({ status: 500, code: 'server_error', message: 'The form cannot accept submissions right now.' });
  }
  const turnstile = await (deps.verify ?? verifyTurnstile)({
    secret: deps.turnstileSecret,
    token: input.get(TURNSTILE_FIELD)?.at(-1),
    remoteIp: request.headers.get('CF-Connecting-IP'),
    idempotencyKey: submissionId,
  });
  if (!turnstile.ok) {
    console.warn({ event: 'forms.turnstile_failed', ...log, reason: turnstile.reason, error_codes: turnstile.errorCodes });
    return turnstile.reason === 'unavailable'
      ? fail({ status: 503, code: 'turnstile_unavailable', message: 'The spam check could not be completed. Please try again.' })
      : fail({ status: 403, code: 'turnstile_failed', message: 'The spam check failed. Please try again.' });
  }

  const result = validateSubmission(form.fields, input);
  if (!result.ok) {
    return fail({ status: 400, code: 'invalid_data', message: 'Some fields are not valid.', fields: result.errors });
  }

  const submittedAt = contractDateTime((deps.now ?? (() => new Date()))());
  const message: FormSubmissionMessage = { submission_id: submissionId, form_id: form.id, submitted_at: submittedAt, data: result.data };
  if (new TextEncoder().encode(JSON.stringify(message)).byteLength > MAX_MESSAGE_BYTES) {
    return fail({ status: 413, code: 'too_large', message: 'The submission is too large.' });
  }
  try {
    await deps.queue.send(message, { contentType: 'json' });
  } catch (error) {
    console.error({ event: 'forms.queue_failed', ...log, error: String(error) });
    return fail({ status: 503, code: 'unavailable', message: 'The form could not be sent. Please try again.' });
  }
  console.info({ event: 'forms.queued', ...log });

  const email = deps.fromEmail
    ? notificationEmail(form, result.data, {
        from: deps.fromEmail,
        pageUrl: new URL(form.path, request.url).href,
        submissionId,
        submittedAt,
      })
    : null;
  if (email) {
    deps.waitUntil(
      deps.mailer.send(email).then(
        (messageId) => console.info({ event: 'forms.email_sent', ...log, message_id: messageId }),
        (error: unknown) => console.error({ event: 'forms.email_failed', ...log, error: describeError(error) }),
      ),
    );
  } else {
    console.warn({ event: 'forms.email_skipped', ...log, reason: deps.fromEmail ? 'no recipients' : 'FORMS_FROM_EMAIL is not set' });
  }
  return respond(request, form, null);
}

function describeError(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  const code = (error as Error & { code?: unknown }).code;
  return typeof code === 'string' ? `${code}: ${error.message}` : error.message;
}
