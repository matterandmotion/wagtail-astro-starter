// The Worker's entrypoint (cloudflare.config.ts → worker.entrypoint). Static
// files never reach it: Workers static assets answer those first.
//
//   fetch  /media/*  files from R2 (src/lib/media.ts), ahead of Astro, whose
//                    trailing-slash routes would not match file names
//          anything else → Astro: /api/preview/, /api/forms/{id}/, and the
//                    404 page for unknown paths
//   queue  FORMS_QUEUE → deliver submissions to Wagtail; the dead letter
//                    queue → keep in R2, log and alert (src/lib/forms/consumer.ts)
import { handle } from '@astrojs/cloudflare/handler';
import { deliverBatch, handleDeadLetters } from './lib/forms/consumer';
import { cloudflareMailer } from './lib/forms/mailer';
import { handleMedia, MEDIA_PREFIX } from './lib/media';

/**
 * The host search engines may index (src/lib/seo.ts), written by the content
 * sync. A fresh checkout has not synced yet (`astro dev` starts before the
 * loaders run); until then, as on staging, nothing is indexable.
 */
const site =
  Object.values(import.meta.glob<{ indexable_host: string | null }>('./generated/site.json', { eager: true, import: 'default' }))[0] ??
  { indexable_host: null };

/** caches.default: the DOM lib (for src/scripts/) also declares `caches`, and its type wins. */
const edgeCache = () => (caches as unknown as { default: Cache }).default;

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname.startsWith(MEDIA_PREFIX)) {
      return handleMedia(request, {
        bucket: env.MEDIA,
        cache: edgeCache(),
        waitUntil: (promise) => ctx.waitUntil(promise),
        robots: url.host === site.indexable_host ? null : 'noindex',
      });
    }
    return handle(request, env, ctx);
  },

  async queue(batch, env) {
    if (batch.queue === env.FORMS_DEAD_LETTER_QUEUE) {
      await handleDeadLetters(batch, {
        mailer: cloudflareMailer(env.EMAIL),
        from: env.FORMS_FROM_EMAIL,
        alertTo: env.FORMS_ALERT_EMAIL,
        cmsUrl: env.CMS_URL ?? 'the CMS',
        archive: env.MEDIA,
      });
      return;
    }
    if (!env.CMS_URL || !env.FORMS_SIGNING_SECRET) {
      // Nothing can be delivered: retry, so the queue keeps the submissions until this is fixed.
      console.error({ event: 'forms.misconfigured', message: 'CMS_URL or FORMS_SIGNING_SECRET is not set' });
      batch.retryAll({ delaySeconds: 3600 });
      return;
    }
    await deliverBatch(batch, {
      cmsUrl: env.CMS_URL,
      signingSecret: env.FORMS_SIGNING_SECRET,
      deadLetters: env.FORMS_DEAD_LETTERS,
    });
  },
} satisfies ExportedHandler<Env>;
