import { describe, expect, it } from 'vitest';
import type { FormField } from '../src/lib/cms/schemas.ts';
import { InputError, MAX_BODY_BYTES, readFormInput } from '../src/lib/forms/input.ts';
import {
  isValidDate,
  isValidDateTime,
  isValidEmail,
  MESSAGES,
  normalizeUrl,
  validateSubmission,
  type FormInput,
} from '../src/lib/forms/validate.ts';

function field(type: FormField['type'], overrides: Partial<FormField> = {}): FormField {
  return { name: 'f', label: 'F', type, required: false, help_text: '', choices: [], default: '', ...overrides };
}

const input = (values: Record<string, string | string[]>): FormInput =>
  new Map(Object.entries(values).map(([name, value]) => [name, Array.isArray(value) ? value : [value]]));

/** Validates one field named "f" with the given submitted value(s). */
function check(type: FormField['type'], value: string | string[] | undefined, overrides: Partial<FormField> = {}) {
  return validateSubmission([field(type, overrides)], value === undefined ? new Map() : input({ f: value }));
}

const valid = (value: unknown) => ({ ok: true, data: { f: value } });
const invalid = (message: string) => ({ ok: false, errors: { f: [message] } });

describe('emails', () => {
  it.each(['a@example.com', 'first.last+tag@sub.example.co.uk', "o'brien@example.ie", 'user@xn--bcher-kva.example', 'joerg@bücher.de'])(
    'accepts %s',
    (email) => expect(isValidEmail(email)).toBe(true),
  );

  it.each([
    'plain',
    '@example.com',
    'a@',
    'a@localhost',
    'a@example',
    'a@-example.com',
    'a@example-.com',
    'a..b@example.com',
    '.a@example.com',
    'a b@example.com',
    'a@example.c',
    '"quoted"@example.com',
    'a@[127.0.0.1]',
    `${'a'.repeat(250)}@example.com`,
  ])('rejects %s', (email) => expect(isValidEmail(email)).toBe(false));
});

describe('URLs', () => {
  it.each([
    ['https://example.com', 'https://example.com'],
    ['http://example.com/path?q=1#x', 'http://example.com/path?q=1#x'],
    ['example.com/about', 'https://example.com/about'],
    ['//example.com', 'https://example.com'],
    ['https://user:pw@example.com:8080/', 'https://user:pw@example.com:8080/'],
    ['http://192.168.0.1/', 'http://192.168.0.1/'],
    ['http://localhost:3000', 'http://localhost:3000'],
    ['https://example.com./', 'https://example.com./'],
  ])('accepts %s as %s', (value, url) => expect(normalizeUrl(value)).toBe(url));

  it.each([
    'javascript:alert(1)',
    'ftp://example.com/file',
    'mailto:a@example.com',
    'https://',
    'https://exa mple.com',
    'https://example',
    'https://-example.com',
    'http://[::1]/',
    `https://example.com/${'a'.repeat(2050)}`,
  ])('rejects %s', (value) => expect(normalizeUrl(value)).toBeNull());
});

describe('dates and times', () => {
  it('accepts real ISO dates only', () => {
    expect(isValidDate('2026-12-14')).toBe(true);
    expect(isValidDate('2028-02-29')).toBe(true);
    expect(isValidDate('2026-02-29')).toBe(false);
    expect(isValidDate('2026-13-01')).toBe(false);
    expect(isValidDate('0000-01-01')).toBe(false);
    expect(isValidDate('14/12/2026')).toBe(false);
    expect(isValidDate('2026-12-14T10:00')).toBe(false);
  });

  it('accepts what datetime-local inputs send', () => {
    expect(isValidDateTime('2026-12-14T10:00')).toBe(true);
    expect(isValidDateTime('2026-12-14T10:00:30')).toBe(true);
    expect(isValidDateTime('2026-12-14 10:00:30.123456')).toBe(true);
    expect(isValidDateTime('2026-12-14T24:00')).toBe(false);
    expect(isValidDateTime('2026-12-14T10:60')).toBe(false);
    expect(isValidDateTime('2026-12-14T10:00Z')).toBe(false);
    expect(isValidDateTime('2026-12-14')).toBe(false);
  });
});

describe('validateSubmission', () => {
  it('validates each field type', () => {
    expect(check('singleline', '  Ada  ')).toEqual(valid('Ada'));
    expect(check('singleline', 'a'.repeat(256))).toEqual(invalid(MESSAGES.tooLong(255)));
    expect(check('multiline', 'line 1\nline 2')).toEqual(valid('line 1\nline 2'));
    expect(check('multiline', 'a'.repeat(10_001))).toEqual(invalid(MESSAGES.tooLong(10_000)));
    expect(check('hidden', 'a'.repeat(1_001))).toEqual(invalid(MESSAGES.tooLong(1_000)));
    expect(check('email', 'a@example.com')).toEqual(valid('a@example.com'));
    expect(check('email', 'nope')).toEqual(invalid(MESSAGES.email));
    expect(check('url', 'example.com')).toEqual(valid('https://example.com'));
    expect(check('url', 'javascript:alert(1)')).toEqual(invalid(MESSAGES.url));
    expect(check('number', '-12.5')).toEqual(valid('-12.5'));
    expect(check('number', '1e3')).toEqual(valid('1e3'));
    expect(check('number', 'NaN')).toEqual(invalid(MESSAGES.number));
    expect(check('number', '12,5')).toEqual(invalid(MESSAGES.number));
    expect(check('date', '2026-12-14')).toEqual(valid('2026-12-14'));
    expect(check('date', '2026-02-30')).toEqual(invalid(MESSAGES.date));
    expect(check('datetime', '2026-12-14T10:00')).toEqual(valid('2026-12-14T10:00'));
    expect(check('datetime', 'tomorrow')).toEqual(invalid(MESSAGES.datetime));
  });

  it('accepts only the defined choices', () => {
    const choices = ['Small', 'Large'];
    expect(check('dropdown', 'Small', { choices })).toEqual(valid('Small'));
    expect(check('radio', 'Huge', { choices })).toEqual(invalid(MESSAGES.choice));
    expect(check('checkboxes', ['Small', 'Large'], { choices })).toEqual(valid(['Small', 'Large']));
    expect(check('multiselect', ['Small', 'Huge'], { choices })).toEqual(invalid(MESSAGES.choice));
    expect(check('multiselect', undefined, { choices })).toEqual(valid([]));
    expect(check('checkboxes', undefined, { choices, required: true })).toEqual(invalid(MESSAGES.required));
  });

  it('reads a checkbox the way Django does', () => {
    expect(check('checkbox', 'on')).toEqual(valid(true));
    expect(check('checkbox', 'true')).toEqual(valid(true));
    expect(check('checkbox', 'false')).toEqual(valid(false));
    expect(check('checkbox', '')).toEqual(valid(false));
    expect(check('checkbox', undefined)).toEqual(valid(false));
    expect(check('checkbox', undefined, { required: true })).toEqual(invalid(MESSAGES.required));
  });

  it('applies required to empty and whitespace-only values', () => {
    expect(check('singleline', undefined, { required: true })).toEqual(invalid(MESSAGES.required));
    expect(check('email', '   ', { required: true })).toEqual(invalid(MESSAGES.required));
    expect(check('email', '')).toEqual(valid(''));
    expect(check('dropdown', '', { choices: ['A'] })).toEqual(valid(''));
  });

  it('rejects several values for a single-value field', () => {
    expect(check('singleline', ['a', 'b'])).toEqual(invalid(MESSAGES.single));
  });

  it('rejects NUL characters, as Django does', () => {
    expect(check('multiline', 'a\u0000b')).toEqual(invalid(MESSAGES.nul));
    expect(check('checkboxes', ['A', 'B\u0000'], { choices: ['A', 'B'] })).toEqual(invalid(MESSAGES.nul));
    expect(check('checkbox', '\u0000')).toEqual(invalid(MESSAGES.nul));
  });

  it('keeps only defined fields and reports every invalid one', () => {
    const fields = [field('singleline', { name: 'name', required: true }), field('email', { name: 'email', required: true })];
    expect(validateSubmission(fields, input({ name: 'Ada', email: 'ada@example.com', extra: 'x' }))).toEqual({
      ok: true,
      data: { name: 'Ada', email: 'ada@example.com' },
    });
    expect(validateSubmission(fields, input({ email: 'x' }))).toEqual({
      ok: false,
      errors: { name: [MESSAGES.required], email: [MESSAGES.email] },
    });
  });
});

describe('readFormInput', () => {
  const post = (body: BodyInit, headers: Record<string, string> = {}) =>
    readFormInput(new Request('https://www.example.com/api/forms/7/', { method: 'POST', body, headers }));

  it('reads URL-encoded bodies, keeping repeated names', async () => {
    const result = await post('name=Ada+L&services=A&services=B', { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8' });
    expect(Object.fromEntries(result)).toEqual({ name: ['Ada L'], services: ['A', 'B'] });
  });

  it('reads multipart bodies without files', async () => {
    const form = new FormData();
    form.append('name', 'Ada');
    form.append('services', 'A');
    form.append('services', 'B');
    expect(Object.fromEntries(await post(form))).toEqual({ name: ['Ada'], services: ['A', 'B'] });
  });

  it('rejects file uploads', async () => {
    const form = new FormData();
    form.append('cv', new Blob(['x']), 'cv.pdf');
    await expect(post(form)).rejects.toMatchObject({ status: 400, code: 'files_not_supported' });
  });

  it('maps JSON like the contract maps it to form input', async () => {
    const body = JSON.stringify({ name: 'Ada', age: 36, services: ['A', 'B'], newsletter: true, terms: false, note: null });
    expect(Object.fromEntries(await post(body, { 'Content-Type': 'application/json' }))).toEqual({
      name: ['Ada'],
      age: ['36'],
      services: ['A', 'B'],
      newsletter: ['on'],
    });
  });

  it.each([
    ['not json', 'not valid JSON'],
    ['[1, 2]', 'must be an object'],
    ['{"a": {"b": 1}}', 'Unsupported value for "a"'],
    ['{"a": [[1]]}', 'Unsupported value for "a"'],
  ])('rejects the JSON body %s', async (body, message) => {
    await expect(post(body, { 'Content-Type': 'application/json' })).rejects.toThrow(message);
  });

  it('rejects other content types with 415', async () => {
    await expect(post('x', { 'Content-Type': 'text/plain' })).rejects.toMatchObject({ status: 415 });
    await expect(post('x')).rejects.toMatchObject({ status: 415 });
  });

  it(`rejects bodies over ${MAX_BODY_BYTES} bytes with 413`, async () => {
    const big = `a=${'x'.repeat(MAX_BODY_BYTES)}`;
    const error = await post(big, { 'Content-Type': 'application/x-www-form-urlencoded' }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(InputError);
    expect(error).toMatchObject({ status: 413, code: 'too_large' });
  });
});
