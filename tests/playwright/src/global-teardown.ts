/**
 * Playwright globalTeardown — shuts down the panel uvicorn subprocess.
 *
 * v0.15.x fix: mock-api-server stop moved into suite.spec.ts afterAll
 * (it starts in beforeAll alongside the test process).
 */

import { stopPanelServer } from './panel-server.js';

export default async function globalTeardown(): Promise<void> {
  await stopPanelServer();
  console.log('[global-teardown] Panel server stopped');
}
