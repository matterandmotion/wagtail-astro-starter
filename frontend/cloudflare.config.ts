import { bindings, defineConfig, triggers } from 'cf/config';
import type { DeadLetter } from './src/lib/forms/consumer.ts';
import type { FormSubmissionMessage } from './src/lib/forms/message.ts';

// ---- Per site: everything that differs between sites is in this block. ----
// The Worker, and the prefix of its bucket and queues.
const SITE = 'wagtail-astro-starter';
// Sender of form notifications and alerts: an address on a domain onboarded
// to Cloudflare Email Service.
const FORMS_FROM_EMAIL = 'forms@example.com';
// Where to report form submissions that could not be stored in the CMS.
// Required once the site is live and has a form: the build fails without it
// (scripts/build.mjs). Empty on staging logs a warning on every build.
export const FORMS_ALERT_EMAIL: string = '';
// ---------------------------------------------------------------------------

const FORMS_QUEUE = `${SITE}-forms`;
const FORMS_DEAD_LETTER_QUEUE = `${SITE}-forms-dlq`;
// The consumer must know the queues' retry limits (src/lib/forms/queues.ts;
// test/queues.test.ts keeps both in step). Not imported from there: a module
// that is part of the Worker cannot also be loaded with this file in `astro dev`.
const FORMS_MAX_RETRIES = 12;
const DEAD_LETTER_MAX_RETRIES = 10;
// The backend origin comes from the build environment, where the content
// loaders read it too, so it is set once per site (Workers Builds variable).
// Bound only when set: the adapter copies text bindings into process.env,
// and a placeholder would hide a missing CMS_URL from the loaders.
const CMS_URL = process.env.CMS_URL?.trim();

export default defineConfig({
  worker: {
    name: SITE,
    compatibilityDate: '2026-12-01',
    // Media, previews and form posts (src/worker.ts); the adapter's own
    // entrypoint handles the rest through Astro.
    entrypoint: './src/worker.ts',
    assets: { notFoundHandling: '404-page' },
    env: {
      // Wagtail uploads land here; the Worker serves them at /media/*.
      MEDIA: bindings.r2({ name: `${SITE}-media` }),
      ...(CMS_URL ? { CMS_URL: bindings.text(CMS_URL) } : {}),
      // The backend's preview-only token (HEADLESS_PREVIEW_TOKEN: previews and
      // globals only), so the Worker never holds the build token. Its own name:
      // the adapter copies .dev.vars secrets into process.env, and must not
      // replace the build's CMS_BUILD_TOKEN.
      CMS_PREVIEW_TOKEN: bindings.secret(),
      TURNSTILE_SECRET_KEY: bindings.secret(),
      // Shared with the backend (FORMS_SIGNING_SECRET there) to sign deliveries.
      FORMS_SIGNING_SECRET: bindings.secret(),
      FORMS_QUEUE: bindings.queue<FormSubmissionMessage>({ name: FORMS_QUEUE }),
      // The consumer sends submissions the backend will never accept straight here.
      FORMS_DEAD_LETTERS: bindings.queue<DeadLetter>({ name: FORMS_DEAD_LETTER_QUEUE }),
      // Its name, to tell its batches apart in the queue handler.
      FORMS_DEAD_LETTER_QUEUE: bindings.text(FORMS_DEAD_LETTER_QUEUE),
      FORMS_FROM_EMAIL: bindings.text(FORMS_FROM_EMAIL),
      FORMS_ALERT_EMAIL: bindings.text(FORMS_ALERT_EMAIL),
      EMAIL: bindings.sendEmail({ allowedSenderAddresses: [FORMS_FROM_EMAIL] }),
    },
    triggers: [
      // Deliveries back off from 1 minute to 1 hour (src/lib/forms/consumer.ts):
      // 12 retries span about 7 hours before a submission is dead-lettered.
      triggers.queue({
        name: FORMS_QUEUE,
        deadLetterQueue: FORMS_DEAD_LETTER_QUEUE,
        maxBatchSize: 10,
        maxBatchTimeout: 5,
        maxRetries: FORMS_MAX_RETRIES,
        // Only if the consumer itself throws; deliveries set their own delay.
        retryDelay: 60,
      }),
      // Each dead letter is kept in R2, with one alert per batch; a failed
      // alert is retried for about 2 days (src/lib/forms/queues.ts).
      triggers.queue({
        name: FORMS_DEAD_LETTER_QUEUE,
        maxBatchSize: 50,
        maxBatchTimeout: 60,
        maxRetries: DEAD_LETTER_MAX_RETRIES,
      }),
    ],
    // /cdn-cgi/image/... for images on the site's own zone (src/lib/images.ts).
    images: { urlTransformations: { enabled: true } },
    observability: { enabled: true },
    // Served only on the site's custom domain, attached per site.
    workersDev: false,
    previewUrls: false,
  },
});
