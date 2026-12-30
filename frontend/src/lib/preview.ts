// GET /api/preview/?content_type=…&token=… (the Worker's preview route,
// src/pages/api/preview.astro): Wagtail's preview panel loads this URL in an
// iframe. The draft and the globals come from the backend's headless API with
// the Worker's own token and pass the same schemas as a build; any failure is
// a friendly page with the right status, never a half-rendered draft.
import { CmsError, type CmsClient } from './cms/client.ts';
import type { Entry, Globals } from './cms/schemas.ts';

export type PreviewResult =
  | { ok: true; entry: Entry; globals: Globals }
  | { ok: false; status: 400 | 404 | 500 | 502 | 503; title: string; message: string };

const MAX_PARAM_LENGTH = 512;

export interface PreviewConfig {
  cmsUrl: string | undefined;
  token: string | undefined;
}

// One machine's own names. A browser treats each as a different origin, so in
// local development an admin opened on http://localhost:8000 could not frame
// a preview whose CMS_URL is http://127.0.0.1:8000. A production CMS_URL is
// never one of these, so production framing stays exactly CMS_URL's origin.
const LOOPBACK_HOSTS = ['localhost', '127.0.0.1', '[::1]'];

/** The origins allowed to frame a preview: CMS_URL's, or every loopback name for its port. */
function cmsFrameOrigins(cmsUrl: string | undefined): string[] {
  if (!cmsUrl) return [];
  let url: URL;
  try {
    url = new URL(cmsUrl);
  } catch {
    // An invalid CMS_URL is reported by loadPreview; framing stays same-origin only.
    return [];
  }
  if (!LOOPBACK_HOSTS.includes(url.hostname)) return [url.origin];
  const port = url.port ? `:${url.port}` : '';
  return LOOPBACK_HOSTS.map((host) => `${url.protocol}//${host}${port}`);
}

/**
 * Headers for every preview response, error pages included: never cached or
 * indexed, and only the CMS may frame it (Wagtail's preview panel).
 */
export function previewHeaders(cmsUrl: string | undefined): Record<string, string> {
  return {
    'Content-Type': 'text/html; charset=utf-8',
    'Cache-Control': 'no-store',
    'X-Robots-Tag': 'noindex, nofollow',
    'Content-Security-Policy': ["frame-ancestors 'self'", ...cmsFrameOrigins(cmsUrl)].join(' '),
    'Referrer-Policy': 'no-referrer',
    'X-Content-Type-Options': 'nosniff',
  };
}

export async function loadPreview(
  params: URLSearchParams,
  config: PreviewConfig,
  createClient: (options: { baseUrl: string; token: string }) => Pick<CmsClient, 'preview' | 'globals'>,
): Promise<PreviewResult> {
  const contentType = params.get('content_type') ?? '';
  const token = params.get('token') ?? '';
  if (!contentType || !token || contentType.length > MAX_PARAM_LENGTH || token.length > MAX_PARAM_LENGTH) {
    return {
      ok: false,
      status: 400,
      title: 'Incomplete preview link',
      message: 'This preview link is missing its content type or token. Open the preview again from the CMS.',
    };
  }
  if (!config.cmsUrl || !config.token) {
    console.error({ event: 'preview.misconfigured', message: 'CMS_URL or CMS_PREVIEW_TOKEN is not set' });
    return { ok: false, status: 500, title: 'Preview is not set up', message: 'This site is not configured for previews yet.' };
  }

  try {
    const client = createClient({ baseUrl: config.cmsUrl, token: config.token });
    const [preview, globals] = await Promise.all([client.preview(contentType, token), client.globals()]);
    return { ok: true, entry: preview.entry, globals };
  } catch (error) {
    if (!(error instanceof CmsError)) throw error;
    console.error({ event: 'preview.failed', status: error.status, code: error.code, message: error.message });
    if (error.status === 400 || error.status === 404) {
      return {
        ok: false,
        status: 404,
        title: 'Preview not found',
        message: 'This preview has expired or no longer exists. Open the preview again from the CMS.',
      };
    }
    if (error.retryable) {
      return {
        ok: false,
        status: 503,
        title: 'CMS unavailable',
        message: 'The CMS could not be reached to load this preview. Try again in a moment.',
      };
    }
    // 401/403 (wrong CMS_PREVIEW_TOKEN), a contract mismatch, an invalid CMS_URL.
    return {
      ok: false,
      status: 502,
      title: 'Preview failed',
      message: 'The CMS answered in a way this site does not understand. The details are in the Worker logs.',
    };
  }
}
