// Turnstile server-side validation (Siteverify). Tokens are single-use and
// valid for 300 s; a retry after a network failure reuses the same
// idempotency key so Cloudflare does not count it as a replayed token.
// https://developers.cloudflare.com/turnstile/get-started/server-side-validation/

export const SITEVERIFY_URL = 'https://challenges.cloudflare.com/turnstile/v0/siteverify';
const MAX_TOKEN_LENGTH = 2048;

export interface TurnstileOptions {
  secret: string;
  token: string | undefined;
  /** CF-Connecting-IP of the visitor. */
  remoteIp: string | null;
  /** A UUID; the submission id is used, so one submission is one verification. */
  idempotencyKey: string;
  fetch?: typeof fetch;
  timeoutMs?: number;
  attempts?: number;
}

export type TurnstileResult =
  | { ok: true }
  /** missing/rejected: the visitor must solve the challenge again; unavailable: Siteverify could not answer. */
  | { ok: false; reason: 'missing' | 'rejected' | 'unavailable'; errorCodes: string[] };

interface SiteverifyResponse {
  success?: unknown;
  'error-codes'?: unknown;
}

export async function verifyTurnstile(options: TurnstileOptions): Promise<TurnstileResult> {
  const { secret, token, remoteIp, idempotencyKey } = options;
  if (!token) return { ok: false, reason: 'missing', errorCodes: ['missing-input-response'] };
  if (token.length > MAX_TOKEN_LENGTH) return { ok: false, reason: 'rejected', errorCodes: ['invalid-input-response'] };

  const doFetch = options.fetch ?? fetch;
  const attempts = options.attempts ?? 2;
  const body = new URLSearchParams({ secret, response: token, idempotency_key: idempotencyKey });
  if (remoteIp) body.set('remoteip', remoteIp);

  let errorCodes: string[] = [];
  for (let attempt = 1; attempt <= attempts; attempt++) {
    try {
      const response = await doFetch(SITEVERIFY_URL, {
        method: 'POST',
        body,
        signal: AbortSignal.timeout(options.timeoutMs ?? 10_000),
      });
      if (response.status >= 500) {
        errorCodes = [`http-${response.status}`];
        continue;
      }
      const result = (await response.json()) as SiteverifyResponse;
      errorCodes = Array.isArray(result['error-codes']) ? result['error-codes'].map(String) : [];
      if (result.success === true) return { ok: true };
      // Cloudflare's advice for internal-error is to retry; every other code is final.
      if (!errorCodes.includes('internal-error')) return { ok: false, reason: 'rejected', errorCodes };
    } catch (error) {
      errorCodes = [error instanceof Error && error.name === 'TimeoutError' ? 'timeout' : 'request-failed'];
    }
  }
  return { ok: false, reason: 'unavailable', errorCodes };
}
