import { describe, expect, it } from 'vitest';
import { checkFormsAlert } from '../scripts/lib/forms-alert.mjs';

describe('checkFormsAlert', () => {
  it('fails a live site with forms and no alert address', () => {
    expect(checkFormsAlert({ alertEmail: '', status: 'live', formPages: 2 })).toEqual({
      level: 'error',
      message:
        'the site has 2 form pages but FORMS_ALERT_EMAIL in cloudflare.config.ts is empty: ' +
        'nobody would be told about a submission the CMS could not store',
    });
  });

  it('only warns on staging, so a new site can be built first', () => {
    expect(checkFormsAlert({ alertEmail: ' ', status: 'staging', formPages: 1 })).toMatchObject({ level: 'warning' });
  });

  it('is satisfied by an address, or by a site without forms', () => {
    expect(checkFormsAlert({ alertEmail: 'ops@example.com', status: 'live', formPages: 3 }).level).toBe('ok');
    expect(checkFormsAlert({ alertEmail: '', status: 'live', formPages: 0 }).level).toBe('ok');
  });
});
