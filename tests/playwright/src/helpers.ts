/**
 * Test helpers shared across test files.
 *
 * - `resetState()` — call in beforeEach to return mock to known-good state
 * - `apiRequest()` — make direct calls to the mock API for state setup
 * - `hwMode()` — returns true when running with --hw-in-loop
 * - `withProfileRestore()` — wraps test body with try/finally state restore (HW mode)
 */

import { Page, APIRequestContext, expect } from '@playwright/test';
import { resetMockState, getState, Mode } from './mock-state.js';
import { MOCK_API_PORT } from './mock-api-server.js';

export const PANEL_BASE = process.env.PANEL_BASE_URL || 'http://localhost:8765';
export const HA_BASE = process.env.HA_BASE_URL || `http://localhost:${MOCK_API_PORT}`;
export const PROFILE_ID = 'living_room';
// HW-in-loop: real HA base URL. Override for your own install via HA_HW_URL;
// defaults to the universal HA mDNS name (no hardcoded LAN IP).
export const HA_HW_URL = process.env.HA_HW_URL || 'http://homeassistant.local:8123';

// HW-in-loop mode detection
export const HW_IN_LOOP =
  process.argv.includes('--hw-in-loop') || process.env.HW_IN_LOOP === '1';

export function resetState(): void {
  if (!HW_IN_LOOP) {
    resetMockState();
  }
}

/**
 * Directly call the mock API to set up state before a test.
 * In HW mode, calls the real HA API instead.
 */
export async function apiPatchLimits(
  request: APIRequestContext,
  updates: Record<string, unknown>
): Promise<void> {
  const token = process.env.HA_TOKEN || 'mock-token';
  const baseUrl = HW_IN_LOOP
    ? `${HA_HW_URL}/api/appletv_mgmt`
    : `${HA_BASE}/api/appletv_mgmt`;

  const r = await request.patch(`${baseUrl}/profiles/${PROFILE_ID}/limits`, {
    data: updates,
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
    },
  });
  if (!r.ok()) {
    throw new Error(`apiPatchLimits failed: ${r.status()} ${await r.text()}`);
  }
}

/**
 * Navigate to the panel dashboard and wait for content to load.
 */
export async function gotoPanel(page: Page, path = '/admin'): Promise<void> {
  await page.goto(`${PANEL_BASE}${path}`);
  // Wait for htmx to load the state fragment
  await page.waitForLoadState('networkidle');
}

/**
 * Wait for an audit entry with given action to appear in the audit feed.
 * Polls by navigating to the dashboard and inspecting DOM.
 */
export async function waitForAuditEntry(
  page: Page,
  action: string,
  { timeout = 8000 }: { timeout?: number } = {}
): Promise<void> {
  // Re-render the actions fragment by triggering htmx
  await page.waitForFunction(
    (action) => {
      const items = Array.from(document.querySelectorAll('.action-row'));
      return items.some((el) => el.textContent?.includes(action));
    },
    action,
    { timeout }
  );
}

/**
 * In HW mode: read current profile state; after test, restore it.
 * In mock mode: just run the test body directly.
 */
export async function withProfileRestore(
  request: APIRequestContext,
  testFn: () => Promise<void>
): Promise<void> {
  if (!HW_IN_LOOP) {
    await testFn();
    return;
  }

  // HW mode: read and restore
  const token = process.env.HA_TOKEN || '';
  if (!token) throw new Error('HW_IN_LOOP requires HA_TOKEN env var');

  const baseUrl = `${HA_HW_URL}/api/appletv_mgmt`;
  const limitsResp = await request.get(`${baseUrl}/profiles/${PROFILE_ID}/limits`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  const originalLimits = await limitsResp.json();

  try {
    await testFn();
  } finally {
    // Restore known-good state
    await request.patch(`${baseUrl}/profiles/${PROFILE_ID}/limits`, {
      data: {
        mode: originalLimits.mode ?? 'enforced',
        daily_budget_min: originalLimits.daily_budget_min,
      },
      headers: {
        Authorization: `Bearer ${token}`,
        'Content-Type': 'application/json',
      },
    });
    // Clear adult mode
    await request.delete(`${baseUrl}/profiles/${PROFILE_ID}/adult_mode`, {
      headers: { Authorization: `Bearer ${token}` },
    }).catch(() => {}); // ignore if not active
  }
}

/**
 * Assert mock state directly (mock mode only).
 */
export function assertMockMode(
  expected: Mode
): void {
  if (!HW_IN_LOOP) {
    const actual = getState().profile.mode;
    if (actual !== expected) {
      throw new Error(`Expected mock profile mode=${expected} but got ${actual}`);
    }
  }
}

/**
 * The effective-state banner text for each effective state (§3.9).
 */
export const EFFECTIVE_STATE_BANNER: Record<string, string> = {
  paused: 'Integration paused',
  adult_mode: 'Adult mode until',
  monitor_only: 'Monitor only — not enforcing',
  enforcing_failed: "Couldn't block",
  // ok, warning, grace, enforcing have no banner — just the badge
};
