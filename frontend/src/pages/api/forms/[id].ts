// POST /api/forms/{id}/: CMS form submissions (src/lib/forms/submit.ts).
// The registry is generated from the content store by the pages loader on
// every build and bundled into the Worker only (src/lib/forms/registry.ts).
import type { APIRoute } from 'astro';
import { env } from 'cloudflare:workers';
import registryJson from '../../../generated/forms.json';
import { cloudflareMailer } from '../../../lib/forms/mailer';
import { formRegistrySchema } from '../../../lib/forms/registry';
import { handleFormPost, methodNotAllowed } from '../../../lib/forms/submit';

export const prerender = false;

const registry = formRegistrySchema.parse(registryJson);

export const POST: APIRoute = ({ request, params, locals }) =>
  handleFormPost(request, params.id, {
    registry,
    queue: env.FORMS_QUEUE,
    mailer: cloudflareMailer(env.EMAIL),
    fromEmail: env.FORMS_FROM_EMAIL,
    turnstileSecret: env.TURNSTILE_SECRET_KEY,
    waitUntil: (promise) => locals.cfContext.waitUntil(promise),
  });

export const ALL: APIRoute = ({ request }) => methodNotAllowed(request);
