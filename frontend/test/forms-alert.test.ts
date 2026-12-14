import { describe, expect, it } from 'vitest';
import { formsAlertWarning } from '../scripts/lib/forms-alert.mjs';

describe('formsAlertWarning', () => {
  it('warns about a site with forms and no alert address', () => {
    expect(formsAlertWarning({ alertEmail: ' ', formPages: 2 })).toBe(
      'the site has 2 form pages but FORMS_ALERT_EMAIL in cloudflare.config.ts is empty: ' +
        'nobody is told about a submission the CMS could not store (it is only kept in R2 under form-dead-letters/)',
    );
    expect(formsAlertWarning({ alertEmail: '', formPages: 1 })).toMatch(/^the site has 1 form page but/);
  });

  it('has nothing to say with an address, or without forms', () => {
    expect(formsAlertWarning({ alertEmail: 'ops@example.com', formPages: 3 })).toBeNull();
    expect(formsAlertWarning({ alertEmail: '', formPages: 0 })).toBeNull();
  });
});
