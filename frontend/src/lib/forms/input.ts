// Reads a form submission body into the same shape whatever its encoding:
// URL-encoded and multipart bodies (browsers) or JSON (scripts). JSON values
// map the way the contract maps them back to form input: a list is several
// values, true is "on", false and null are absent.
import type { FormInput } from './validate.ts';

/** Far above any contact form, far below the Worker's own limits. */
export const MAX_BODY_BYTES = 64 * 1024;

export class InputError extends Error {
  override name = 'InputError';
  readonly status: 400 | 413 | 415;
  readonly code: string;

  constructor(status: 400 | 413 | 415, code: string, message: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const tooLarge = () => new InputError(413, 'too_large', `The submission is larger than ${MAX_BODY_BYTES / 1024} KiB.`);

function mediaType(request: Request): string {
  return (request.headers.get('Content-Type') ?? '').split(';')[0]!.trim().toLowerCase();
}

async function readBody(request: Request): Promise<ArrayBuffer> {
  const declared = Number(request.headers.get('Content-Length'));
  if (declared > MAX_BODY_BYTES) throw tooLarge();
  const body = await request.arrayBuffer();
  if (body.byteLength > MAX_BODY_BYTES) throw tooLarge();
  return body;
}

function add(input: FormInput, name: string, value: string): void {
  const values = input.get(name);
  if (values) values.push(value);
  else input.set(name, [value]);
}

function jsonValues(name: string, value: unknown): string[] {
  if (value === null || value === false) return [];
  if (value === true) return ['on'];
  if (typeof value === 'string') return [value];
  if (typeof value === 'number' && Number.isFinite(value)) return [String(value)];
  if (Array.isArray(value)) return value.flatMap((item) => (Array.isArray(item) ? invalidJson(name) : jsonValues(name, item)));
  return invalidJson(name);
}

function invalidJson(name: string): never {
  throw new InputError(400, 'invalid_payload', `Unsupported value for "${name}": use strings, numbers, booleans or lists.`);
}

function fromJson(text: string): FormInput {
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    throw new InputError(400, 'invalid_payload', 'The body is not valid JSON.');
  }
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    throw new InputError(400, 'invalid_payload', 'The JSON body must be an object of field values.');
  }
  const input: FormInput = new Map();
  for (const [name, value] of Object.entries(body)) {
    for (const item of jsonValues(name, value)) add(input, name, item);
  }
  return input;
}

async function fromMultipart(body: ArrayBuffer, contentType: string): Promise<FormInput> {
  let form: FormData;
  try {
    form = await new Response(body, { headers: { 'Content-Type': contentType } }).formData();
  } catch {
    throw new InputError(400, 'invalid_payload', 'The multipart body could not be parsed.');
  }
  const input: FormInput = new Map();
  for (const [name, value] of form) {
    if (typeof value !== 'string') throw new InputError(400, 'files_not_supported', 'File uploads are not supported.');
    add(input, name, value);
  }
  return input;
}

export async function readFormInput(request: Request): Promise<FormInput> {
  const type = mediaType(request);
  if (type === 'application/x-www-form-urlencoded') {
    const input: FormInput = new Map();
    for (const [name, value] of new URLSearchParams(new TextDecoder().decode(await readBody(request)))) add(input, name, value);
    return input;
  }
  if (type === 'multipart/form-data') {
    return fromMultipart(await readBody(request), request.headers.get('Content-Type')!);
  }
  if (type === 'application/json') return fromJson(new TextDecoder().decode(await readBody(request)));
  throw new InputError(
    415,
    'invalid_content_type',
    'Send the form as application/x-www-form-urlencoded, multipart/form-data or application/json.',
  );
}
