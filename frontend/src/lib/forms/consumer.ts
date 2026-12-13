// Queue consumers for form submissions (src/worker.ts).
//
// FORMS_QUEUE: deliver each submission to Wagtail's form intake, signed afresh
// on every attempt (contract). 2xx → ack. 400 and 404 are permanent (the
// backend will never accept it) → ack and log. Anything else (401 after a
// secret rotation or clock skew, 5xx, timeouts, the backend asleep or
// deploying) → retry with a growing delay; after the queue's max_retries the
// message moves to the dead letter queue.
//
// Dead letter queue: log every submission in full (it is the last record of
// it) and email one alert per batch to FORMS_ALERT_EMAIL, if set.
import type { Mailer } from './mailer.ts';
import { formSubmissionMessageSchema, submissionBody, type FormSubmissionMessage } from './message.ts';
import { signSubmission } from './signature.ts';

/** 1 min, doubling up to 1 h: with max_retries 12 the attempts span about 7 hours. */
export function retryDelaySeconds(attempts: number): number {
  return Math.min(60 * 2 ** Math.max(0, attempts - 1), 3600);
}

export interface DeliveryOptions {
  /** Backend origin (CMS_URL). */
  cmsUrl: string;
  /** FORMS_SIGNING_SECRET, shared with the backend. */
  signingSecret: string;
  fetch?: typeof fetch;
  /** Unix time in milliseconds. */
  now?: () => number;
  /** Generous: an idle backend is started on the first request. */
  timeoutMs?: number;
}

export type DeliveryOutcome =
  | { kind: 'delivered'; status: number; detail: string }
  | { kind: 'permanent'; status: number; detail: string }
  | { kind: 'retry'; detail: string };

async function errorCode(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { error?: { code?: unknown }; status?: unknown };
    return String(body.error?.code ?? body.status ?? '');
  } catch {
    return '';
  }
}

export async function deliverSubmission(message: FormSubmissionMessage, options: DeliveryOptions): Promise<DeliveryOutcome> {
  const url = `${options.cmsUrl.replace(/\/+$/, '')}/api/headless/v1/forms/${message.form_id}/submissions`;
  const body = submissionBody(message);
  const timestamp = Math.floor((options.now ?? Date.now)() / 1000);
  let response: Response;
  try {
    response = await (options.fetch ?? fetch)(url, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-Headless-Timestamp': String(timestamp),
        'X-Headless-Signature': await signSubmission(options.signingSecret, timestamp, body),
      },
      body,
      signal: AbortSignal.timeout(options.timeoutMs ?? 30_000),
    });
  } catch (error) {
    const timedOut = error instanceof Error && error.name === 'TimeoutError';
    return { kind: 'retry', detail: timedOut ? 'timed out' : `network error (${String(error)})` };
  }
  const detail = `HTTP ${response.status} ${await errorCode(response)}`.trim();
  if (response.ok) return { kind: 'delivered', status: response.status, detail };
  if (response.status === 400 || response.status === 404) return { kind: 'permanent', status: response.status, detail };
  return { kind: 'retry', detail };
}

/**
 * Delivers a batch one message at a time, each message acked or retried on
 * its own: one submission the backend rejects never holds back the others.
 */
export async function deliverBatch(batch: MessageBatch<unknown>, options: DeliveryOptions): Promise<void> {
  for (const message of batch.messages) {
    const parsed = formSubmissionMessageSchema.safeParse(message.body);
    if (!parsed.success) {
      console.error({ event: 'forms.delivery_permanent_failure', message_id: message.id, detail: 'malformed message', body: message.body });
      message.ack();
      continue;
    }
    const submission = parsed.data;
    const log = { form_id: submission.form_id, submission_id: submission.submission_id, attempts: message.attempts };
    const outcome = await deliverSubmission(submission, options);
    if (outcome.kind === 'delivered') {
      console.info({ event: 'forms.delivered', ...log, detail: outcome.detail });
      message.ack();
    } else if (outcome.kind === 'permanent') {
      // The notification email went out when the visitor submitted; only the CMS record is missing.
      console.error({ event: 'forms.delivery_permanent_failure', ...log, detail: outcome.detail, submission });
      message.ack();
    } else {
      const delaySeconds = retryDelaySeconds(message.attempts);
      console.warn({ event: 'forms.delivery_retry', ...log, detail: outcome.detail, retry_in_seconds: delaySeconds });
      message.retry({ delaySeconds });
    }
  }
}

export interface DeadLetterOptions {
  mailer: Mailer;
  /** FORMS_FROM_EMAIL. */
  from: string | undefined;
  /** FORMS_ALERT_EMAIL; empty for none. */
  alertTo: string | undefined;
  /** Identifies the site in the alert (CMS_URL). */
  cmsUrl: string;
}

/** The alert for submissions that could not be stored, with their data so nothing is lost. */
export function deadLetterAlert(bodies: readonly unknown[], cmsUrl: string): { subject: string; text: string } {
  const count = bodies.length;
  const lines = [
    `${count} form ${count === 1 ? 'submission' : 'submissions'} could not be stored in the CMS at ${cmsUrl} after every retry.`,
    'The notification emails were sent when the visitors submitted; these records are missing from Wagtail.',
    'Check the Worker logs for the reason, then enter them by hand if needed.',
    '',
  ];
  for (const body of bodies) {
    lines.push(JSON.stringify(body, null, 2), '');
  }
  return { subject: `Form submissions not stored (${cmsUrl})`.replace(/[\r\n]+/g, ' '), text: lines.join('\n') };
}

export async function handleDeadLetters(batch: MessageBatch<unknown>, options: DeadLetterOptions): Promise<void> {
  const bodies = batch.messages.map((message) => message.body);
  console.error({ event: 'forms.dead_letter', count: bodies.length, submissions: bodies });
  if (!options.alertTo || !options.from) {
    console.warn({ event: 'forms.dead_letter_alert_skipped', reason: 'FORMS_ALERT_EMAIL or FORMS_FROM_EMAIL is not set' });
    batch.ackAll();
    return;
  }
  const { subject, text } = deadLetterAlert(bodies, options.cmsUrl);
  try {
    const messageId = await options.mailer.send({ from: options.from, to: [options.alertTo], subject, text });
    console.info({ event: 'forms.dead_letter_alert_sent', count: bodies.length, message_id: messageId });
    batch.ackAll();
  } catch (error) {
    console.error({ event: 'forms.dead_letter_alert_failed', error: String(error) });
    batch.retryAll({ delaySeconds: 300 });
  }
}
