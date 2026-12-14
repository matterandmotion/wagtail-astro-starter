import { describe, expect, it } from 'vitest';
import config from '../cloudflare.config.ts';
import { DEAD_LETTER_MAX_RETRIES, FORMS_MAX_RETRIES } from '../src/lib/forms/queues.ts';

describe('queue limits', () => {
  it('are the same in the consumer and the queue triggers', () => {
    const triggers = config.worker.triggers as { name: string; maxRetries?: number; deadLetterQueue?: string }[];
    const forms = triggers.find((trigger) => trigger.deadLetterQueue !== undefined)!;
    const deadLetters = triggers.find((trigger) => trigger.name === forms.deadLetterQueue)!;
    expect(forms.maxRetries).toBe(FORMS_MAX_RETRIES);
    expect(deadLetters.maxRetries).toBe(DEAD_LETTER_MAX_RETRIES);
  });
});
