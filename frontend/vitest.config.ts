import { defineConfig } from 'vitest/config';

export default defineConfig({
  test: {
    include: ['test/**/*.test.ts'],
    // The mock CMS and gate tests start servers and write temp files.
    testTimeout: 20_000,
  },
});
