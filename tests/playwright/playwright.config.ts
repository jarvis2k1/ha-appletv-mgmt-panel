import { defineConfig, devices } from '@playwright/test';
import { TEST_USER_ID } from './src/panel-server';

// --hw-in-loop flag: passed as `npm test -- --hw-in-loop` or via env var
const hwInLoop = process.argv.includes('--hw-in-loop') || process.env.HW_IN_LOOP === '1';

export default defineConfig({
  testDir: './src',
  timeout: 30_000,
  retries: hwInLoop ? 0 : 1,  // no retries in HW mode (avoid double side-effects)
  workers: 1,                  // serial: mock server is a singleton
  reporter: [['list'], ['html', { open: 'never' }]],

  use: {
    // The mock server spins up at this base URL
    baseURL: process.env.PANEL_BASE_URL || 'http://localhost:8765',
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    // Tests run inside ingress context, so no X-Ingress-Path by default.
    // The mock server handles /admin directly.
    extraHTTPHeaders: {
      // Simulate same-origin: tells CSRF guard this is a legit request.
      Origin: 'http://localhost:8765',
      // v0.10.0 — the panel enforces its own allow-list of HA user ids read
      // from this ingress header, and is deliberately fail-closed: with no
      // header (or an unlisted id) every request is 403. panel-server.ts
      // puts this same id in allowed_user_ids.
      'X-Remote-User-Id': TEST_USER_ID,
    },
    // Panel CSRF guard checks client IP; mock server must be on loopback.
  },

  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
  ],

  // The globalSetup / globalTeardown spin up the mock panel + mock HA servers.
  globalSetup: './src/global-setup.ts',
  globalTeardown: './src/global-teardown.ts',
});
