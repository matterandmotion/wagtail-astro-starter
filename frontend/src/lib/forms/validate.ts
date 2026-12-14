// Server-side validation of a submission against its Wagtail form fields.
// Wagtail validates the stored submission again with Django's form fields;
// a submission it rejects never reaches the CMS (the notification email has
// already gone out), so every rule here is at least as strict as Django's
// for the same field type (Wagtail's FormBuilder, Django 5.2 validators).
import type { FormField } from '../cms/schemas.ts';

/** The parts of a form field that validation looks at. */
type Field = Pick<FormField, 'name' | 'type' | 'required' | 'choices'>;

/** Submitted values by field name, the way a browser posts them (repeated names → several values). */
export type FormInput = Map<string, string[]>;
export type FormValue = string | string[] | boolean;
export type SubmissionData = Record<string, FormValue>;
export type ValidationResult =
  | { ok: true; data: SubmissionData }
  | { ok: false; errors: Record<string, string[]> };

/**
 * Maximum lengths in UTF-16 code units, which never undercount Django's
 * characters. Django caps singleline at 255, URLs at 2048 and emails at 320;
 * the others are sensible limits for a contact form.
 */
export const MAX_LENGTHS = {
  singleline: 255,
  multiline: 10_000,
  email: 254,
  url: 2048,
  number: 64,
  hidden: 1_000,
} as const;

export const MESSAGES = {
  required: 'This field is required.',
  single: 'Send only one value for this field.',
  email: 'Enter a valid email address.',
  url: 'Enter a valid URL.',
  number: 'Enter a number.',
  date: 'Enter a valid date (YYYY-MM-DD).',
  datetime: 'Enter a valid date and time.',
  choice: 'Select a valid choice.',
  nul: 'Null characters are not allowed.',
  tooLong: (max: number) => `Use at most ${max} characters.`,
};

// Django's hostname, domain and TLD patterns. The `u` flag keeps characters
// outside the Basic Multilingual Plane out of the ¡-￿ range, as in Python.
const UNICODE_LETTERS = '\\u00a1-\\uffff';
const HOSTNAME = `[a-z${UNICODE_LETTERS}0-9](?:[a-z${UNICODE_LETTERS}0-9-]{0,61}[a-z${UNICODE_LETTERS}0-9])?`;
const DOMAIN = `(?:\\.(?!-)[a-z${UNICODE_LETTERS}0-9-]{1,63}(?<!-))*`;
const TLD = `\\.(?!-)(?:[a-z${UNICODE_LETTERS}-]{2,63}|xn--[a-z0-9]{1,59})(?<!-)`;
// Django also accepts quoted local parts, IP literals and "localhost"; a contact form does not need them.
const EMAIL_USER = new RegExp("^[-!#$%&'*+/=?^_`{}|~0-9A-Z]+(?:\\.[-!#$%&'*+/=?^_`{}|~0-9A-Z]+)*$", 'iu');
const EMAIL_DOMAIN = new RegExp(`^${HOSTNAME}${DOMAIN}${TLD}$`, 'iu');
const IPV4 =
  '(?:0|25[0-5]|2[0-4][0-9]|1[0-9]?[0-9]?|[1-9][0-9]?)(?:\\.(?:0|25[0-5]|2[0-4][0-9]|1[0-9]?[0-9]?|[1-9][0-9]?)){3}';
// Django's URLValidator without IPv6 hosts; only http and https are accepted.
const URL_PATTERN = new RegExp(
  `^(?:[a-z0-9.+-]*)://(?:[^\\s:@/]+(?::[^\\s:@/]*)?@)?(?<host>${IPV4}|${HOSTNAME}${DOMAIN}${TLD}\\.?|localhost)(?::[0-9]{1,5})?(?:[/?#][^\\s]*)?$`,
  'iu',
);
const URL_SCHEMES = new Set(['http', 'https']);
// What Python's Decimal() accepts, minus NaN and Infinity (Django rejects those too).
const NUMBER = /^[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?$/i;
const DATE = /^([0-9]{4})-([0-9]{2})-([0-9]{2})$/;
// What <input type="datetime-local"> sends; Django parses it with fromisoformat().
const DATETIME = /^([0-9]{4})-([0-9]{2})-([0-9]{2})[T ]([0-9]{2}):([0-9]{2})(?::([0-9]{2})(?:\.[0-9]{1,6})?)?$/;

export function isValidEmail(value: string): boolean {
  if (value.length > MAX_LENGTHS.email) return false;
  const at = value.lastIndexOf('@');
  if (at < 1) return false;
  return EMAIL_USER.test(value.slice(0, at)) && EMAIL_DOMAIN.test(value.slice(at + 1));
}

/**
 * The URL to store, or null when invalid. Like Django's URLField, a value
 * without a scheme gets one (https, as Wagtail's URLField assumes).
 */
export function normalizeUrl(value: string): string | null {
  const colon = value.indexOf(':');
  const scheme = colon > 0 ? value.slice(0, colon) : '';
  const hasScheme = /^[a-z][^/]*$/i.test(scheme);
  const url = hasScheme ? value : value.startsWith('//') ? `https:${value}` : `https://${value}`;
  if (url.length > MAX_LENGTHS.url) return null;
  if (!URL_SCHEMES.has(url.split('://')[0]!.toLowerCase())) return null;
  const match = URL_PATTERN.exec(url);
  const host = match?.groups?.host;
  return host && host.length <= 253 ? url : null;
}

function isRealDate(year: number, month: number, day: number): boolean {
  if (year < 1 || month < 1 || month > 12 || day < 1) return false;
  const date = new Date(Date.UTC(2000, month - 1, day));
  date.setUTCFullYear(year);
  return date.getUTCMonth() === month - 1 && date.getUTCDate() === day;
}

export function isValidDate(value: string): boolean {
  const match = DATE.exec(value);
  return Boolean(match && isRealDate(Number(match[1]), Number(match[2]), Number(match[3])));
}

export function isValidDateTime(value: string): boolean {
  const match = DATETIME.exec(value);
  if (!match || !isRealDate(Number(match[1]), Number(match[2]), Number(match[3]))) return false;
  const [hour, minute, second] = [match[4], match[5], match[6] ?? '0'].map(Number) as [number, number, number];
  return hour < 24 && minute < 60 && second < 60;
}

/** Django's CheckboxInput: anything but a missing value, "" or "false" is checked. */
function isChecked(values: string[]): boolean {
  return values.some((value) => value !== '' && value.toLowerCase() !== 'false');
}

type FieldCheck = { value: FormValue } | { error: string };

function checkText(field: Field, value: string): FieldCheck {
  if (value === '') return field.required ? { error: MESSAGES.required } : { value };
  switch (field.type) {
    case 'email':
      return isValidEmail(value) ? { value } : { error: MESSAGES.email };
    case 'url': {
      const url = normalizeUrl(value);
      return url ? { value: url } : { error: MESSAGES.url };
    }
    case 'number':
      return value.length <= MAX_LENGTHS.number && NUMBER.test(value) ? { value } : { error: MESSAGES.number };
    case 'date':
      return isValidDate(value) ? { value } : { error: MESSAGES.date };
    case 'datetime':
      return isValidDateTime(value) ? { value } : { error: MESSAGES.datetime };
    case 'dropdown':
    case 'radio':
      return field.choices.includes(value) ? { value } : { error: MESSAGES.choice };
    default: {
      const max = MAX_LENGTHS[field.type as keyof typeof MAX_LENGTHS] ?? MAX_LENGTHS.singleline;
      return value.length <= max ? { value } : { error: MESSAGES.tooLong(max) };
    }
  }
}

function checkField(field: Field, raw: string[]): FieldCheck {
  // Django's form fields refuse NUL (and PostgreSQL cannot store it).
  if (raw.some((value) => value.includes('\0'))) return { error: MESSAGES.nul };
  // Django strips surrounding whitespace from every text value.
  const values = raw.map((value) => value.trim());
  switch (field.type) {
    case 'checkbox': {
      const checked = isChecked(values);
      return field.required && !checked ? { error: MESSAGES.required } : { value: checked };
    }
    case 'checkboxes':
    case 'multiselect': {
      const chosen = values.filter((value) => value !== '');
      if (chosen.length === 0) return field.required ? { error: MESSAGES.required } : { value: [] };
      return chosen.every((value) => field.choices.includes(value)) ? { value: chosen } : { error: MESSAGES.choice };
    }
    default:
      if (values.length > 1) return { error: MESSAGES.single };
      return checkText(field, values[0] ?? '');
  }
}

/** Validates every defined field; inputs that are not fields of the form are ignored. */
export function validateSubmission(fields: readonly Field[], input: FormInput): ValidationResult {
  const data: SubmissionData = {};
  const errors: Record<string, string[]> = {};
  for (const field of fields) {
    const result = checkField(field, input.get(field.name) ?? []);
    if ('error' in result) errors[field.name] = [result.error];
    else data[field.name] = result.value;
  }
  return Object.keys(errors).length > 0 ? { ok: false, errors } : { ok: true, data };
}
