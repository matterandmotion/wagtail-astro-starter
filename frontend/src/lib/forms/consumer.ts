// Queue consumers for form submissions (src/worker.ts).
//
// FORMS_QUEUE: deliver each submission to Wagtail's form intake, signed afresh
// on every attempt (contract). 2xx → ack. The backend stores every signed,
// well-formed submission (flagging those the form no longer accepts), so 400
// and 404 mean it never will: the submission goes to the dead letter queue
// at once. Anything else (401 after a secret rotation or clock skew, 5xx,
// timeouts, the backend asleep or deploying) → retry with a growing delay;
// after the queue's max_retries the message moves to the dead letter queue.
//
// Dead letter queue: the last stop, so nothing may be lost here. Each
// submission is logged in full and kept in the site's R2 bucket, and one
// alert per batch goes to FORMS_ALERT_EMAIL. A failed alert is retried with
// a growing delay; only on the queue's last delivery is a submission given
// up on, and then it is still in R2 and in the logs.
import type { Mailer } from './mailer.ts';
import { formSubmissionMessageSchema, submissionBody, type FormSubmissionMessage } from './message.ts';
import { DEAD_LETTER_ARCHIVE_PREFIX, DEAD_LETTER_MAX_RETRIES, DEAD_LETTER_RETENTION_DAYS } from './queues.ts';
import { signSubmission } from './signature.ts';

/** 1 min, doubling up to 1 h: with max_retries 12 the attempts span about 7 hours. */
export function retryDelaySeconds(attempts: number): number {
  return Math.min(60 * 2 ** Math.max(0, attempts - 1), 3600);
}

/** 5 min, doubling up to 12 h, while a dead-letter alert cannot be sent. */
export function deadLetterRetryDelaySeconds(attempts: number): number {
  return Math.min(300 * 2 ** Math.max(0, attempts - 1), 43_200);
}

/** What goes on the dead letter queue: the message as it was, and why it could not be delivered. */
export type DeadLetter = Record<string, unknown> & { delivery_failure?: string };

function deadLetter(body: unknown, deliveryFailure: string): DeadLetter {
  const fields = typeof body === 'object' && body !== null && !Array.isArray(body) ? body : { body };
  return { ...fields, delivery_failure: deliveryFailure };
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

export interface BatchOptions extends DeliveryOptions {
  /** The dead letter queue (its producer binding), for submissions the backend will never accept. */
  deadLetters: { send(body: DeadLetter): Promise<unknown> };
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
 * Moves a message the backend will never accept to the dead letter queue.
 * If even that fails, the message is retried: after max_retries the queue
 * dead-letters it by itself.
 */
async function sendToDeadLetters(message: Message<unknown>, failure: string, log: object, options: BatchOptions) {
  try {
    await options.deadLetters.send(deadLetter(message.body, failure));
    // The notification email went out when the visitor submitted; only the CMS record is missing.
    console.error({ event: 'forms.delivery_permanent_failure', ...log, detail: failure });
    message.ack();
  } catch (error) {
    const delaySeconds = retryDelaySeconds(message.attempts);
    console.error({ event: 'forms.dead_letter_send_failed', ...log, detail: failure, error: String(error), retry_in_seconds: delaySeconds });
    message.retry({ delaySeconds });
  }
}

/**
 * Delivers a batch one message at a time, each message acked or retried on
 * its own: one submission the backend rejects never holds back the others.
 */
export async function deliverBatch(batch: MessageBatch<unknown>, options: BatchOptions): Promise<void> {
  for (const message of batch.messages) {
    const parsed = formSubmissionMessageSchema.safeParse(message.body);
    if (!parsed.success) {
      await sendToDeadLetters(message, 'malformed message', { message_id: message.id, attempts: message.attempts }, options);
      continue;
    }
    const submission = parsed.data;
    const log = { form_id: submission.form_id, submission_id: submission.submission_id, attempts: message.attempts };
    const outcome = await deliverSubmission(submission, options);
    if (outcome.kind === 'delivered') {
      console.info({ event: 'forms.delivered', ...log, detail: outcome.detail });
      message.ack();
    } else if (outcome.kind === 'permanent') {
      await sendToDeadLetters(message, outcome.detail, log, options);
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
  /** FORMS_ALERT_EMAIL; empty for none (every build of a site with forms then warns). */
  alertTo: string | undefined;
  /** Identifies the site in the alert (CMS_URL). */
  cmsUrl: string;
  /** The site's R2 bucket (MEDIA), where every dead letter is kept. */
  archive: Pick<R2Bucket, 'put'>;
}

/** The R2 key a dead letter is kept under: by the day it was dead-lettered and its submission id. */
export function deadLetterKey(message: Pick<Message<unknown>, 'id' | 'timestamp' | 'body'>): string {
  const body = message.body as { submission_id?: unknown } | null;
  const id = typeof body?.submission_id === 'string' && /^[0-9a-f-]{36}$/i.test(body.submission_id) ? body.submission_id : message.id;
  return `${DEAD_LETTER_ARCHIVE_PREFIX}${message.timestamp.toISOString().slice(0, 10)}/${id}.json`;
}

export interface ArchivedDeadLetter {
  body: unknown;
  /** Its R2 key, or null if it could not be stored there. */
  archivedAs: string | null;
}

/** The alert for submissions that could not be stored, with their data so nothing is lost. */
export function deadLetterAlert(letters: readonly ArchivedDeadLetter[], cmsUrl: string): { subject: string; text: string } {
  const count = letters.length;
  const lines = [
    `${count} form ${count === 1 ? 'submission' : 'submissions'} could not be stored in the CMS at ${cmsUrl}.`,
    'The notification emails were sent when the visitors submitted; these records are missing from Wagtail.',
    "Check the Worker logs for the reason, then enter them by hand if needed. Each is also kept in the site's",
    `R2 bucket under ${DEAD_LETTER_ARCHIVE_PREFIX} for ${DEAD_LETTER_RETENTION_DAYS} days, after which a lifecycle rule deletes it;`,
    'delete it there sooner once dealt with.',
    '',
  ];
  for (const { body, archivedAs } of letters) {
    lines.push(`R2 key: ${archivedAs ?? '(could not be stored in R2)'}`, JSON.stringify(body, null, 2), '');
  }
  return { subject: `Form submissions not stored (${cmsUrl})`.replace(/[\r\n]+/g, ' '), text: lines.join('\n') };
}

async function archive(message: Message<unknown>, bucket: DeadLetterOptions['archive']): Promise<string | null> {
  const key = deadLetterKey(message);
  try {
    await bucket.put(key, `${JSON.stringify(message.body, null, 2)}\n`, { httpMetadata: { contentType: 'application/json' } });
    return key;
  } catch (error) {
    console.error({ event: 'forms.dead_letter_archive_failed', key, error: String(error) });
    return null;
  }
}

/** Sends the alert: true if sent, false if sending failed, null if no alert is configured. */
async function alert(letters: readonly ArchivedDeadLetter[], options: DeadLetterOptions): Promise<boolean | null> {
  if (!options.alertTo || !options.from) {
    console.warn({ event: 'forms.dead_letter_alert_skipped', reason: 'FORMS_ALERT_EMAIL or FORMS_FROM_EMAIL is not set' });
    return null;
  }
  const { subject, text } = deadLetterAlert(letters, options.cmsUrl);
  try {
    const messageId = await options.mailer.send({ from: options.from, to: [options.alertTo], subject, text });
    console.info({ event: 'forms.dead_letter_alert_sent', count: letters.length, message_id: messageId });
    return true;
  } catch (error) {
    console.error({ event: 'forms.dead_letter_alert_failed', error: String(error) });
    return false;
  }
}

export async function handleDeadLetters(batch: MessageBatch<unknown>, options: DeadLetterOptions): Promise<void> {
  const letters: ArchivedDeadLetter[] = [];
  for (const message of batch.messages) letters.push({ body: message.body, archivedAs: await archive(message, options.archive) });
  console.error({ event: 'forms.dead_letter', count: letters.length, submissions: letters });
  const alerted = await alert(letters, options);

  for (const [index, message] of batch.messages.entries()) {
    const { archivedAs } = letters[index]!;
    // Someone was told, or (without an alert address) the submission is kept in R2.
    if (alerted === true || (alerted === null && archivedAs)) {
      message.ack();
    } else if (message.attempts > DEAD_LETTER_MAX_RETRIES) {
      // The queue's last delivery: it drops the message now whatever happens.
      console.error({ event: 'forms.dead_letter_given_up', message_id: message.id, archived_as: archivedAs, body: message.body });
      message.ack();
    } else {
      message.retry({ delaySeconds: deadLetterRetryDelaySeconds(message.attempts) });
    }
  }
}
