// Outgoing email behind a small interface, so another provider can replace
// Cloudflare Email Service by implementing `Mailer`.
import type { FormDefinition } from './registry.ts';
import type { SubmissionData } from './validate.ts';

export interface MailMessage {
  from: string;
  to: string[];
  subject: string;
  /** Plain text only: submitted values are never interpreted as HTML. */
  text: string;
  replyTo?: string | undefined;
}

export interface Mailer {
  /** Sends the message; resolves with the provider's message id, rejects on failure. */
  send(message: MailMessage): Promise<string>;
}

/** Cloudflare Email Service through a `send_email` binding. */
export function cloudflareMailer(binding: Pick<SendEmail, 'send'>): Mailer {
  return {
    async send({ from, to, subject, text, replyTo }) {
      const result = await binding.send({ from, to, subject, text, ...(replyTo ? { replyTo } : {}) });
      return result.messageId;
    },
  };
}

/** Header values come from the CMS and from visitors: never let them add header lines. */
function headerValue(value: string): string {
  return value.replace(/[\r\n]+/g, ' ').trim();
}

function display(value: SubmissionData[string] | undefined): string {
  if (value === undefined || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (Array.isArray(value)) return value.length > 0 ? value.join(', ') : '—';
  return value;
}

export interface NotificationContext {
  from: string;
  /** The form page on the host the visitor used. */
  pageUrl: string;
  submissionId: string;
  submittedAt: string;
}

/**
 * The notification for the site owner: every field in form order, with the
 * submitter's email address (the first email field) as Reply-To. Null when
 * the form has no recipients.
 */
export function notificationEmail(form: FormDefinition, data: SubmissionData, context: NotificationContext): MailMessage | null {
  if (form.notification.to.length === 0) return null;
  const lines: string[] = [];
  for (const field of form.fields) {
    lines.push(`${field.label || field.name}:`, display(data[field.name]), '');
  }
  lines.push('--', `Form: ${form.title} (${context.pageUrl})`, `Submitted: ${context.submittedAt}`, `Submission id: ${context.submissionId}`, '');
  const replyTo = form.fields.find((field) => field.type === 'email' && typeof data[field.name] === 'string' && data[field.name] !== '');
  return {
    from: context.from,
    to: form.notification.to,
    subject: headerValue(form.notification.subject) || headerValue(`New submission: ${form.title}`),
    text: lines.join('\n'),
    replyTo: replyTo ? headerValue(data[replyTo.name] as string) : undefined,
  };
}
