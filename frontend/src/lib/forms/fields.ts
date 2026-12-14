// Inputs that CmsForm adds next to the CMS fields. Both names contain a
// hyphen, which Wagtail field names (underscores only) never do.

/** The honeypot: hidden from people, but bots tend to fill it in. */
export const HONEYPOT_FIELD = 'fax-number';

/** The token that the Turnstile widget adds to the form. */
export const TURNSTILE_FIELD = 'cf-turnstile-response';
