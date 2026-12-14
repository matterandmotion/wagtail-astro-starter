// Fail-closed client for the backend's headless API (contract/README.md).
// Every failure throws: non-2xx, timeout, malformed JSON, unknown schema
// version, schema mismatch. GET requests are retried with backoff, but only
// for network errors, timeouts and 5xx. Used by the content loaders and the
// build wrapper (plain Node, hence erasable TypeScript and `.ts` imports),
// and by the Worker's preview route.
import { z } from 'astro/zod';
import {
  entriesResponseSchema,
  globalsSchema,
  manifestSchema,
  previewResponseSchema,
  redirectsSchema,
  SCHEMA_VERSION,
  type EntriesResponse,
  type Globals,
  type Manifest,
  type PreviewResponse,
  type Redirects,
} from './schemas.ts';

export const MAX_IDS_PER_REQUEST = 100;

export interface CmsClientOptions {
  /** Backend origin, e.g. https://cms.example.com (CMS_URL). */
  baseUrl: string;
  /** Bearer token for the headless API (CMS_BUILD_TOKEN at build time, CMS_PREVIEW_TOKEN in the Worker). */
  token: string;
  /** Per-attempt timeout. Generous by default: the first call may wake an idle backend. */
  timeoutMs?: number;
  /** Total attempts for retryable failures. */
  attempts?: number;
  /** Delay before the first retry; doubles on each further retry. */
  retryDelayMs?: number;
  fetch?: typeof fetch;
  sleep?: (ms: number) => Promise<void>;
  onRetry?: (message: string) => void;
}

export class CmsError extends Error {
  readonly status: number | undefined;
  readonly code: string | undefined;
  readonly retryable: boolean;

  constructor(message: string, options: { status?: number; code?: string; retryable?: boolean; cause?: unknown } = {}) {
    super(message, { cause: options.cause });
    this.name = 'CmsError';
    this.status = options.status;
    this.code = options.code;
    this.retryable = options.retryable ?? false;
  }
}

export interface CmsEnv {
  CMS_URL?: string | undefined;
  CMS_BUILD_TOKEN?: string | undefined;
  CMS_TIMEOUT_MS?: string | undefined;
}

/** Reads client options from the environment; missing values are a clear error. */
export function cmsOptionsFromEnv(env: CmsEnv): CmsClientOptions {
  const missing = (['CMS_URL', 'CMS_BUILD_TOKEN'] as const).filter((key) => !env[key]?.trim());
  if (missing.length > 0) {
    throw new CmsError(
      `Missing ${missing.join(' and ')}. Set them in the build environment (or frontend/.env locally); ` +
        'the build cannot run without the CMS.',
    );
  }
  const options: CmsClientOptions = { baseUrl: env.CMS_URL!.trim(), token: env.CMS_BUILD_TOKEN!.trim() };
  if (env.CMS_TIMEOUT_MS) {
    const timeoutMs = Number(env.CMS_TIMEOUT_MS);
    if (!Number.isInteger(timeoutMs) || timeoutMs <= 0) {
      throw new CmsError(`CMS_TIMEOUT_MS must be a positive integer, got ${JSON.stringify(env.CMS_TIMEOUT_MS)}`);
    }
    options.timeoutMs = timeoutMs;
  }
  return options;
}

export interface CmsClient {
  manifest(): Promise<Manifest>;
  entries(ids: readonly string[]): Promise<EntriesResponse>;
  globals(): Promise<Globals>;
  redirects(): Promise<Redirects>;
  /** A draft, by the content type and token Wagtail put in the preview URL. */
  preview(contentType: string, token: string): Promise<PreviewResponse>;
}

export function createCmsClient(options: CmsClientOptions): CmsClient {
  let apiBase: URL;
  try {
    apiBase = new URL(`${options.baseUrl.replace(/\/+$/, '')}/api/headless/v1/`);
  } catch (cause) {
    throw new CmsError(`CMS_URL is not a valid URL: ${JSON.stringify(options.baseUrl)}`, { cause });
  }
  const timeoutMs = options.timeoutMs ?? 30_000;
  const attempts = options.attempts ?? 4;
  const retryDelayMs = options.retryDelayMs ?? 1_000;
  const doFetch = options.fetch ?? fetch;
  const sleep = options.sleep ?? ((ms: number) => new Promise((resolve) => setTimeout(resolve, ms)));

  async function attempt(url: URL, label: string): Promise<unknown> {
    let response: Response;
    let text: string;
    try {
      // The timeout covers reading the body too, not just the headers.
      response = await doFetch(url, {
        headers: { Authorization: `Bearer ${options.token}`, Accept: 'application/json' },
        signal: AbortSignal.timeout(timeoutMs),
      });
      text = await response.text();
    } catch (cause) {
      const timedOut = cause instanceof Error && cause.name === 'TimeoutError';
      const reason = timedOut ? `timed out after ${timeoutMs} ms` : `network error (${describe(cause)})`;
      throw new CmsError(`CMS ${label} ${reason}`, { retryable: true, cause });
    }

    if (!response.ok) {
      const detail = errorDetail(text);
      throw new CmsError(`CMS ${label} failed: HTTP ${response.status}${detail.text}`, {
        status: response.status,
        ...(detail.code ? { code: detail.code } : {}),
        retryable: response.status >= 500,
      });
    }

    let body: unknown;
    try {
      body = JSON.parse(text);
    } catch (cause) {
      throw new CmsError(`CMS ${label} returned malformed JSON (HTTP ${response.status})`, { cause });
    }
    const version = (body as { schema_version?: unknown } | null)?.schema_version;
    if (version !== SCHEMA_VERSION) {
      throw new CmsError(
        `CMS ${label} speaks schema_version ${JSON.stringify(version)}, but this frontend only knows ` +
          `version ${SCHEMA_VERSION}. Upgrade the frontend before building against this backend.`,
      );
    }
    return body;
  }

  async function get<T>(path: string, schema: z.ZodType<T>, label = `GET ${path.split('?')[0]}`): Promise<T> {
    const url = new URL(path, apiBase);
    let body: unknown;
    for (let n = 1; ; n++) {
      try {
        body = await attempt(url, label);
        break;
      } catch (error) {
        if (!(error instanceof CmsError) || !error.retryable || n >= attempts) throw error;
        const delay = retryDelayMs * 2 ** (n - 1);
        options.onRetry?.(`${error.message}; retrying in ${delay} ms (attempt ${n + 1} of ${attempts})`);
        await sleep(delay);
      }
    }
    const result = schema.safeParse(body);
    if (!result.success) {
      throw new CmsError(`CMS ${label} does not match the contract:\n${z.prettifyError(result.error)}`);
    }
    return result.data;
  }

  return {
    manifest: () => get('manifest', manifestSchema),
    globals: () => get('globals', globalsSchema),
    redirects: () => get('redirects', redirectsSchema),
    async entries(ids) {
      if (ids.length === 0 || ids.length > MAX_IDS_PER_REQUEST) {
        throw new CmsError(`entries() takes 1 to ${MAX_IDS_PER_REQUEST} ids, got ${ids.length}`);
      }
      const query = new URLSearchParams({ ids: ids.join(',') });
      return get(`entries?${query}`, entriesResponseSchema);
    },
    // The label leaves out the query: the preview token must not end up in logs.
    preview: (contentType, token) =>
      get(`preview?${new URLSearchParams({ content_type: contentType, token })}`, previewResponseSchema),
  };
}

function describe(error: unknown): string {
  if (!(error instanceof Error)) return String(error);
  const cause = error.cause instanceof Error ? `: ${error.cause.message}` : '';
  return `${error.message}${cause}`;
}

/** Extracts the contract's `{"error": {"code", "message"}}` body, if present. */
function errorDetail(text: string): { text: string; code?: string } {
  try {
    const { error } = JSON.parse(text) as { error?: { code?: unknown; message?: unknown } };
    if (error && typeof error.code === 'string') {
      const message = typeof error.message === 'string' ? `: ${error.message}` : '';
      return { text: ` (${error.code}${message})`, code: error.code };
    }
  } catch {
    // Not a contract error body (e.g. a proxy's HTML error page).
  }
  return { text: '' };
}
