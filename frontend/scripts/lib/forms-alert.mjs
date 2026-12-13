// @ts-check
// A live site with forms must have FORMS_ALERT_EMAIL (cloudflare.config.ts):
// it is how anyone learns of a submission the CMS could not store. The
// submission is also kept in R2 and the logs, but nobody looks there unasked.
// Failing the build is the signal that reaches a person; staging sites only
// get a warning, so a new site can be built before its addresses are known.

/**
 * @param {{ alertEmail: string, status: 'staging' | 'live', formPages: number }} input
 * @returns {{ level: 'ok' | 'warning' | 'error', message: string }}
 */
export function checkFormsAlert({ alertEmail, status, formPages }) {
  if (alertEmail.trim() !== '' || formPages === 0) return { level: 'ok', message: '' };
  const message =
    `the site has ${formPages} form ${formPages === 1 ? 'page' : 'pages'} but FORMS_ALERT_EMAIL in cloudflare.config.ts is empty: ` +
    'nobody would be told about a submission the CMS could not store';
  return status === 'live' ? { level: 'error', message } : { level: 'warning', message };
}
