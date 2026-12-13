// The message the form endpoint puts on FORMS_QUEUE and the consumer
// delivers to Wagtail (contract: POST forms/{page_id}/submissions).
import { z } from 'astro/zod';

const formValue = z.union([z.string(), z.array(z.string()), z.boolean()]);

export const formSubmissionMessageSchema = z.object({
  submission_id: z.uuid(),
  form_id: z.number().int().positive(),
  submitted_at: z.iso.datetime(),
  data: z.record(z.string(), formValue),
});

export type FormSubmissionMessage = z.infer<typeof formSubmissionMessageSchema>;

/** The exact bytes posted to Wagtail (and signed). */
export function submissionBody(message: FormSubmissionMessage): string {
  const { submission_id, submitted_at, data } = message;
  return JSON.stringify({ submission_id, submitted_at, data });
}

/** ISO 8601 in UTC with `Z`, whole seconds, as the contract writes datetimes. */
export function contractDateTime(date: Date): string {
  return date.toISOString().replace(/\.[0-9]{3}Z$/, 'Z');
}
