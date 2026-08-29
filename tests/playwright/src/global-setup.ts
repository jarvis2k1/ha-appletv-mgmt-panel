/**
 * Playwright globalSetup — starts the panel uvicorn subprocess.
 *
 * v0.15.x fix: the mock API server is NO LONGER started here. It moved
 * into `test.beforeAll` inside suite.spec.ts so it runs in the worker
 * process and shares `mock-state._state` with the test code (Playwright
 * globalSetup runs in its own Node process; module-level state isn't
 * shared across processes). This file now only handles the panel subprocess.
 */

import { startPanelServer } from './panel-server.js';

export default async function globalSetup(): Promise<void> {
  // 1. (REMOVED) Mock API server now starts in suite.spec.ts beforeAll —
  //    see comment in that file. The panel server below points to it via
  //    the well-known port 8766 regardless of which process hosts it.

  // 2. Start the FastAPI panel (pointing at mock API)
  try {
    await startPanelServer();
    console.log('[global-setup] Panel server started');
  } catch (err) {
    // Panel server failed to start — this is a blocker for UI tests.
    // Write a blocker file so the dev agent can pick it up.
    const fs = await import('fs');
    fs.writeFileSync(
      '/tmp/playwright_blocker_v0.15.md',
      `# Playwright blocker: panel server failed to start\n\n${err}\n\n` +
        `## What's needed\n` +
        `The panel (FastAPI/uvicorn) at \`panel/app/main.py\` needs to support ` +
        `a mock-HA mode where it points to an env-configured \`HA_BASE_URL\` ` +
        `instead of using the Supervisor token flow.\n\n` +
        `Currently \`config.py\` reads \`HA_BASE_URL\` from env — this should work.\n\n` +
        `Likely issue: uvicorn not in PATH, or Python deps not installed.\n\n` +
        `Install: \`cd panel && pip install -r requirements/base.txt uvicorn\`\n`
    );
    console.error('[global-setup] Panel server failed to start:', err);
    console.error('[global-setup] Blocker written to /tmp/playwright_blocker_v0.15.md');
    // Don't throw — let tests fail individually with descriptive messages
    // rather than crashing the whole suite with a cryptic setup error.
  }
}
