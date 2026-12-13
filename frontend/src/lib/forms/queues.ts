// Limits of the form queues that the consumer (src/lib/forms/consumer.ts)
// must know, such as when a delivery is the last one the queue will make.
// The same numbers configure the queue triggers in cloudflare.config.ts;
// test/queues.test.ts fails if the two differ.

/** Deliveries back off from 1 minute to 1 hour: 12 retries span about 7 hours. */
export const FORMS_MAX_RETRIES = 12;

/**
 * Dead letters back off from 5 minutes to 12 hours while the alert cannot be
 * sent: 10 retries span about 2 days, well within the queue's 4-day message
 * retention.
 */
export const DEAD_LETTER_MAX_RETRIES = 10;

/**
 * Where each dead letter is kept in the site's R2 bucket (MEDIA), until
 * someone has dealt with it. Outside `media/`, so the Worker never serves it.
 */
export const DEAD_LETTER_ARCHIVE_PREFIX = 'form-dead-letters/';
