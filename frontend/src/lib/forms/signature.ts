// Signature of a delivery to Wagtail's form intake (contract):
// X-Headless-Signature: sha256={hex HMAC-SHA256(secret, timestamp + "." + raw body)}
// Web Crypto, so the same code runs in the Worker and in Node tests.

const encoder = new TextEncoder();

export async function signSubmission(secret: string, timestamp: number, body: string): Promise<string> {
  const key = await crypto.subtle.importKey('raw', encoder.encode(secret), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const digest = new Uint8Array(await crypto.subtle.sign('HMAC', key, encoder.encode(`${timestamp}.${body}`)));
  return `sha256=${Array.from(digest, (byte) => byte.toString(16).padStart(2, '0')).join('')}`;
}
