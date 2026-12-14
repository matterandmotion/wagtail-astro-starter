// @ts-check
// FORMS_ALERT_EMAIL (cloudflare.config.ts) is how anyone hears of a form
// submission the CMS could not store. Without it such a submission is still
// kept in the site's R2 bucket and the Worker logs, but nobody is told. So
// every build of a site with a form page says so, loudly, staging or live.
// It never fails the build: the address is a developer setting, and the
// editor who publishes the site's first form cannot set it.

/**
 * @param {{ alertEmail: string, formPages: number }} input
 * @returns {string | null} the warning for the build log, or null if there is nothing to say
 */
export function formsAlertWarning({ alertEmail, formPages }) {
  if (alertEmail.trim() !== '' || formPages === 0) return null;
  return (
    `the site has ${formPages} form ${formPages === 1 ? 'page' : 'pages'} but FORMS_ALERT_EMAIL in cloudflare.config.ts is empty: ` +
    'nobody is told about a submission the CMS could not store (it is only kept in R2 under form-dead-letters/)'
  );
}
