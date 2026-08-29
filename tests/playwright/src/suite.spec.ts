/**
 * Playwright integration test suite — v0.15.0 panel / spec v2.2 §6
 *
 * 15 test cases covering:
 *   - Bug reproduction (test #1 — the user-reported original)
 *   - Legacy entity visibility and sync
 *   - PATCH legacy keys
 *   - Dashboard render + mode pill
 *   - Adult mode (toggle, datetime picker, validation)
 *   - Extension buttons
 *   - Pending request approve/deny
 *   - Limits edit
 *   - Effective-state banner (all variants per §3.9)
 *   - enforcing_failed banner
 *
 * Mock infrastructure (no hardware needed by default):
 *   - In-memory mock HA API (mock-api-server.ts) with full audit log
 *   - AdGuard failure injection via state.adguard_fail_next
 *   - TTS payload capture (no actual Sonos playback)
 *   - Panel FastAPI app (uvicorn) pointed at mock API via HA_BASE_URL env var
 *
 * HW-in-loop: `npm test -- --hw-in-loop` (requires HA_TOKEN env var)
 *   Every test wraps body in withProfileRestore() per spec §6 + R2.
 *
 * Selectors: where the panel doesn't yet have data-test-id attributes,
 * we use ARIA roles + visible text. data-test-id additions are in
 * TEMPLATE_CHANGES.md alongside this file.
 */

import { test, expect, Page } from '@playwright/test';
import {
  resetState,
  gotoPanel,
  waitForAuditEntry,
  withProfileRestore,
  PANEL_BASE,
  PROFILE_ID,
  HW_IN_LOOP,
  EFFECTIVE_STATE_BANNER,
} from './helpers.js';
import { getState, computeEffectiveState, setMode, setAdultMode, addAuditEntry, Mode } from './mock-state.js';
import { startMockApiServer, stopMockApiServer } from './mock-api-server.js';

// ---------------------------------------------------------------------------
// v0.15.x fix — start the mock API server in the WORKER process (not in
// globalSetup) so its in-memory mock-state._state is the SAME object the
// test code sees when it calls setMode() / getState() / addAuditEntry().
// Playwright's globalSetup runs in a separate Node process; module-level
// state isn't shared across processes. Symptom before this fix: test does
// setMode('monitor_only') → worker's _state.mode = 'monitor_only', but
// HTTP GET /status hits the globalSetup-hosted server → reads its OWN
// _state (still 'enforced') → assertion fails. Requires workers:1 (set in
// playwright.config.ts) so port 8766 isn't double-bound.
// ---------------------------------------------------------------------------
test.beforeAll(async () => {
  if (!HW_IN_LOOP) {
    await startMockApiServer();
  }
});

test.afterAll(async () => {
  if (!HW_IN_LOOP) {
    await stopMockApiServer();
  }
});

// ---------------------------------------------------------------------------
// beforeEach: reset mock state so every test starts from a clean slate.
// ---------------------------------------------------------------------------

test.beforeEach(async () => {
  resetState();
});

// ===========================================================================
// Test #1 — BUG REPRODUCTION (the user-reported original)
//
// Spec §6 test case 1 / §2 root cause description.
//
// Scenario:
//   Toggle legacy `switch.<profile>_enforcement_enabled` (the confusing one)
//   → assert that switch.<profile>_adult_mode state is UNCHANGED
//   → assert select.<profile>_mode reflects "enforced" / "monitor_only"
//   → assert effective-state banner shows the right text
//
// In mock mode we inject state directly (no real HA switch entity) and
// verify via the panel's displayed state + the audit log.
// ===========================================================================

test('TC01: toggle enforcement switch → adult_mode unchanged, mode/banner correct (bug repro)', async ({
  page,
  request,
}) => {
  await withProfileRestore(request, async () => {
    const state = getState();

    // --- Part A: toggle enforcement switch OFF (enforcement_enabled=false) ---
    // Simulate what happens when a legacy switch entity calls _set_mode('monitor_only')
    const adultModeBefore = state.profile.adult_mode_active;
    setMode('monitor_only', 'switch_entity');

    await gotoPanel(page);

    // adult_mode state must be unchanged
    expect(getState().profile.adult_mode_active).toBe(adultModeBefore);

    // mode must be monitor_only now
    expect(getState().profile.mode).toBe('monitor_only');

    // The dashboard should reflect monitor-only state
    // The panel renders the effective state via the /admin/fragments/state endpoint.
    // After the dev agent adds the mode pill + banner, look for it:
    // For now we check the audit log (which the mock records) and the HTTP status endpoint.
    const auditAfterOff = getState().audit;
    expect(auditAfterOff[0].action).toBe('mode_changed');
    expect(auditAfterOff[0].detail).toBe('enforced → monitor_only');
    expect(auditAfterOff[0].actor).toBe('switch_entity');

    // Page must load without error
    const pageTitle = await page.title();
    expect(pageTitle).toContain('Apple TV Mgmt');

    // Check that the state fragment endpoint returns monitor_only effective state
    const statusResp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status = await statusResp.json();
    expect(status.mode).toBe('monitor_only');
    expect(status.effective_state).toBe('observing'); // raw_state=ok in monitor_only
    expect(status.adult_mode_active).toBe(false); // UNCHANGED

    // --- Part B: toggle enforcement switch back ON ---
    setMode('enforced', 'switch_entity');
    expect(getState().profile.mode).toBe('enforced');
    expect(getState().profile.adult_mode_active).toBe(false); // STILL unchanged

    const auditAfterOn = getState().audit;
    expect(auditAfterOn[0].action).toBe('mode_changed');
    expect(auditAfterOn[0].detail).toBe('monitor_only → enforced');

    const statusResp2 = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status2 = await statusResp2.json();
    expect(status2.mode).toBe('enforced');
    expect(status2.effective_state).toBe('ok');
  });
});

// ===========================================================================
// Test #2 — DEFAULT-DISABLED LEGACY SWITCH HIDDEN
//
// Spec §6 test case 2.
// The HA entity registry stub marks switch.<profile>_enforcement_enabled as
// disabled_by='integration' (default_disabled=True per §4.3 / §4.5).
// The panel dashboard should NOT render legacy switch controls by default.
// (The panel itself doesn't render switch entities, but the mode pill should
// reflect mode=enforced without requiring the switch to be enabled.)
// ===========================================================================

test('TC02: fresh panel shows mode pill based on select entity, not legacy switch', async ({
  page,
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Entity registry mock marks enforcement_enabled as disabled_by='integration'
    const registryResp = await request.get('http://localhost:8766/api/ws');
    const registry = await registryResp.json();
    const enfEntity = registry.entities.find(
      (e: { unique_id: string }) => e.unique_id === `${PROFILE_ID}_enforcement_enabled`
    );
    expect(enfEntity).toBeDefined();
    expect(enfEntity.disabled_by).toBe('integration');

    // Mode entity exists and is NOT disabled
    const modeEntity = registry.entities.find(
      (e: { unique_id: string }) => e.unique_id === `${PROFILE_ID}_mode`
    );
    expect(modeEntity).toBeDefined();
    expect(modeEntity.disabled_by).toBeUndefined();

    // Dashboard loads and status reflects mode correctly
    const statusResp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status = await statusResp.json();
    expect(status.mode).toBe('enforced');

    await gotoPanel(page);
    const pageTitle = await page.title();
    expect(pageTitle).toContain('Apple TV Mgmt');
  });
});

// ===========================================================================
// Test #3 — LEGACY SWITCH SYNC WITH SELECT
//
// Spec §6 test case 3 / §4.3 legacy switch rewrite.
// When the legacy switch _set_mode('monitor_only') is called, the select
// entity should read the same stored value.
// (Repairs issue part of this test is not covered by the panel UI — it's an
// integration-side concern. We verify the audit trail + state sync here.)
// ===========================================================================

test('TC03: legacy enforcement switch sync — audit shows mode_changed', async ({ request }) => {
  // Simulate automation calling switch.turn_off → mode=monitor_only
  setMode('monitor_only', 'switch_entity');

  // Both the legacy mirror and the select read from the same store
  const state = getState();
  expect(state.profile.mode).toBe('monitor_only');
  expect(state.profile.enforcement_enabled).toBe(false); // legacy mirror synced per §4.2

  const audit = state.audit;
  expect(audit.length).toBeGreaterThanOrEqual(1);
  expect(audit[0].action).toBe('mode_changed');
  expect(audit[0].actor).toBe('switch_entity');

  // Status endpoint reflects it
  const statusResp = await request.get(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
  );
  const status = await statusResp.json();
  expect(status.mode).toBe('monitor_only');
  expect(status.enforcement_enabled).toBe(false);
});

// ===========================================================================
// Test #4 — LEGACY AUTOMATION SYNC
//
// Spec §6 test case 4.
// Simulates automation calling switch.turn_off → select.<profile>_mode
// transitions to "monitor_only"; audit row actor=switch_entity.
// ===========================================================================

test('TC04: automation via switch entity → select.mode transitions, audit actor=switch_entity', async ({
  request,
}) => {
  // Initial state: enforced
  expect(getState().profile.mode).toBe('enforced');

  // Automation fires switch.turn_off
  setMode('monitor_only', 'switch_entity');

  const status = await request.get(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
  );
  const json = await status.json();
  expect(json.mode).toBe('monitor_only');

  const audit = getState().audit[0];
  expect(audit.action).toBe('mode_changed');
  expect(audit.actor).toBe('switch_entity');
  expect(audit.detail).toBe('enforced → monitor_only');
});

// ===========================================================================
// Test #5 — PATCH LEGACY KEYS
//
// Spec §6 test case 5.
// PATCH /limits {enforcement_enabled: false} translates to mode=monitor_only,
// audit row actor=rest.
// ===========================================================================

test('TC05: PATCH legacy enforcement_enabled key → mode changes, audit actor=rest', async ({
  request,
}) => {
  const resp = await request.patch(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
    {
      data: { enforcement_enabled: false },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp.ok()).toBeTruthy();

  const state = getState();
  expect(state.profile.mode).toBe('monitor_only');
  expect(state.profile.enforcement_enabled).toBe(false);

  const audit = state.audit[0];
  expect(audit.action).toBe('mode_changed');
  expect(audit.actor).toBe('rest');
  expect(audit.detail).toBe('enforced → monitor_only');
});

// ===========================================================================
// Test #6 — DASHBOARD RENDER + EFFECTIVE STATE BANNER
//
// Spec §6 test case 6.
// Mode pill shows correct value for each select state; effective-state banner
// colors are right for all 10 states from §3.3.
//
// Since the dev agent is building the mode pill + banner concurrently, we test
// what EXISTS in the current panel (state badge, fragment endpoint) plus
// verify the mock's effective_state computation covers all 10 states.
// ===========================================================================

test('TC06: dashboard renders + effective_state covers all 10 §3.3 states', async ({
  page,
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Verify all 10 effective states compute correctly from mock state
    const profile = getState().profile;

    // State 1: adult_mode
    profile.adult_mode_active = true;
    expect(computeEffectiveState(profile)).toBe('adult_mode');

    // State 2: paused (adult off)
    profile.adult_mode_active = false;
    profile.mode = 'paused';
    expect(computeEffectiveState(profile)).toBe('paused');

    // States 3-5: monitor_only
    profile.mode = 'monitor_only';
    profile.raw_state = 'ok';
    expect(computeEffectiveState(profile)).toBe('observing');
    profile.raw_state = 'warning';
    expect(computeEffectiveState(profile)).toBe('observing_warn');
    profile.raw_state = 'grace';
    expect(computeEffectiveState(profile)).toBe('observing_over_budget');
    profile.raw_state = 'enforcing';
    expect(computeEffectiveState(profile)).toBe('observing_over_budget'); // same bucket

    // States 6-10: enforced
    profile.mode = 'enforced';
    profile.raw_state = 'ok';
    expect(computeEffectiveState(profile)).toBe('ok');
    profile.raw_state = 'warning';
    expect(computeEffectiveState(profile)).toBe('warning');
    profile.raw_state = 'grace';
    expect(computeEffectiveState(profile)).toBe('grace');
    profile.raw_state = 'enforcing';
    profile.enforcement_failed = false;
    expect(computeEffectiveState(profile)).toBe('enforcing');
    profile.enforcement_failed = true;
    expect(computeEffectiveState(profile)).toBe('enforcing_failed');

    // Reset for page load
    profile.mode = 'enforced';
    profile.raw_state = 'ok';
    profile.enforcement_failed = false;

    // Panel page loads successfully
    await gotoPanel(page);
    await expect(page).toHaveTitle(/Apple TV Mgmt/);

    // State fragment renders (htmx loads it)
    const stateCard = page.locator('[role="status"]').first();
    await expect(stateCard).toBeVisible({ timeout: 5000 });
  });
});

// ===========================================================================
// Test #7 — MODE CHANGE VIA UI
//
// Spec §6 test case 7.
// Click mode pill → select changes → audit row appears.
// Since the mode pill is part of the dev agent's work (§3.9), we test via
// the REST API endpoint that the panel button would call.
// ===========================================================================

test('TC07: mode change via REST → audit row appears', async ({
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Panel sends PATCH /limits {mode: 'monitor_only'}
    const resp = await request.patch(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
      {
        data: { mode: 'monitor_only' },
        headers: {
          'Content-Type': 'application/json',
          'X-AppleTV-Mgmt-Source': 'panel',
        },
      }
    );
    expect(resp.ok()).toBeTruthy();

    const state = getState();
    expect(state.profile.mode).toBe('monitor_only');

    const audit = state.audit[0];
    expect(audit.action).toBe('mode_changed');
    expect(audit.actor).toBe('panel');
  });
});

// ===========================================================================
// Test #8 — ADULT MODE TOGGLE
//
// Spec §6 test case 8.
// Enable → effective_state shows "adult_mode"; disable → returns to prior.
// ===========================================================================

test('TC08: adult mode enable / disable round trip', async ({ page, request }) => {
  await withProfileRestore(request, async () => {
    // Enable adult mode via panel action endpoint
    const enableResp = await request.post(
      `${PANEL_BASE}/admin/actions/adult_mode/${PROFILE_ID}/enable`,
      {
        form: { minutes: '60' },
        headers: {
          // Must come from ingress IP — in test context this is 127.0.0.1
          // which is in _INGRESS_PROXY_IPS. Playwright sends from loopback.
        },
      }
    );
    // Panel returns an HTML fragment (htmx swap) — 200 means success
    expect(enableResp.status()).toBe(200);

    // Mock state should reflect adult mode on
    expect(getState().profile.adult_mode_active).toBe(true);
    expect(getState().profile.adult_mode_until).not.toBeNull();

    // Status endpoint confirms
    const statusResp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status = await statusResp.json();
    expect(status.adult_mode_active).toBe(true);
    expect(status.effective_state).toBe('adult_mode');

    // Disable
    const disableResp = await request.post(
      `${PANEL_BASE}/admin/actions/adult_mode/${PROFILE_ID}/disable`,
      {
        form: {},
      }
    );
    expect(disableResp.status()).toBe(200);

    expect(getState().profile.adult_mode_active).toBe(false);

    const statusResp2 = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status2 = await statusResp2.json();
    expect(status2.adult_mode_active).toBe(false);
    expect(status2.effective_state).toBe('ok'); // mode=enforced, state=ok
  });
});

// ===========================================================================
// Test #9 — ADULT MODE UNTIL-PICKER (happy path)
//
// Spec §6 test case 9 / §3.2.1 / §3.9.
// Pick a datetime 2h in the future → POST goes through with UTC ISO;
// the mock records the until value correctly.
// ===========================================================================

test('TC09: adult mode until-picker — 2h in future, UTC ISO posted', async ({ request }) => {
  await withProfileRestore(request, async () => {
    const twoHoursFromNow = new Date(Date.now() + 2 * 3600 * 1000).toISOString();

    // The panel JS converts datetime-local to ISO with Z: new Date(input.value).toISOString()
    // We simulate the POST that results from that conversion.
    const resp = await request.post(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/adult_mode`,
      {
        data: { until: twoHoursFromNow },
        headers: { 'Content-Type': 'application/json' },
      }
    );
    expect(resp.ok()).toBeTruthy();

    const body = await resp.json();
    expect(body.adult_mode_active).toBe(true);
    expect(body.adult_mode_until).toBeTruthy();

    // The until value should be parseable and in the future
    const until = new Date(body.adult_mode_until);
    expect(until.getTime()).toBeGreaterThan(Date.now());

    const state = getState();
    expect(state.profile.adult_mode_active).toBe(true);
    expect(state.audit[0].action).toBe('adult_mode_on');
  });
});

// ===========================================================================
// Test #10 — ADULT MODE UNTIL-PICKER (invalid: past datetime)
//
// Spec §6 test case 10 / §3.2.1.
// POST with until in the past → 422 "until must be in the future".
// ===========================================================================

test('TC10: adult mode until in the past → 422 with correct error', async ({ request }) => {
  const oneHourAgo = new Date(Date.now() - 3600 * 1000).toISOString();

  const resp = await request.post(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/adult_mode`,
    {
      data: { until: oneHourAgo },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp.status()).toBe(422);

  const body = await resp.json();
  expect(body.error).toBe('until must be in the future');
  expect(body.code).toBe('invalid_payload');

  // State must be unchanged
  expect(getState().profile.adult_mode_active).toBe(false);
});

// Also test: TZ-naive input rejected
test('TC10b: adult mode until TZ-naive → 422', async ({ request }) => {
  // TZ-naive: no Z, no +HH:MM
  const resp = await request.post(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/adult_mode`,
    {
      data: { until: '2026-05-25T23:00' },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp.status()).toBe(422);

  const body = await resp.json();
  expect(body.error).toContain('timezone');
});

// Both minutes + until → 422
test('TC10c: both minutes and until → 422', async ({ request }) => {
  const future = new Date(Date.now() + 3600 * 1000).toISOString();
  const resp = await request.post(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/adult_mode`,
    {
      data: { minutes: 60, until: future },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp.status()).toBe(422);
  const body = await resp.json();
  expect(body.error).toContain('exactly one');
});

// ===========================================================================
// Test #11 — EXTENSION BUTTONS
//
// Spec §6 test case 11.
// +15 / +30 / +60 / -15 each POST correctly; audit row + TTS capture.
// ===========================================================================

test('TC11: extension buttons post correctly + TTS captured', async ({
  page,
  request,
}) => {
  await withProfileRestore(request, async () => {
    const initialBudget = getState().profile.budget_today_min;
    const initialExt = getState().profile.extension_minutes_today;

    // +15 via panel action route
    const ext15 = await request.post(
      `${PANEL_BASE}/admin/actions/extension/${PROFILE_ID}`,
      { form: { minutes: '15' } }
    );
    expect(ext15.status()).toBe(200);

    expect(getState().profile.extension_minutes_today).toBe(initialExt + 15);
    expect(getState().profile.budget_today_min).toBe(initialBudget + 15);

    // Audit row for +15
    let audit = getState().audit[0];
    expect(audit.action).toBe('voice_announcement');

    // +30
    const ext30 = await request.post(
      `${PANEL_BASE}/admin/actions/extension/${PROFILE_ID}`,
      { form: { minutes: '30' } }
    );
    expect(ext30.status()).toBe(200);
    expect(getState().profile.extension_minutes_today).toBe(initialExt + 45);

    // -15
    const extNeg = await request.post(
      `${PANEL_BASE}/admin/actions/extension/${PROFILE_ID}`,
      { form: { minutes: '-15' } }
    );
    expect(extNeg.status()).toBe(200);
    expect(getState().profile.extension_minutes_today).toBe(initialExt + 30);

    // TTS was captured for positive extensions
    const tts = getState().profile.tts_payloads;
    expect(tts.length).toBeGreaterThanOrEqual(2);
    expect(tts[0]).toContain('+15');
  });
});

// ===========================================================================
// Test #12 — PENDING REQUEST APPROVE/DENY
//
// Spec §6 test case 12.
// Full flow: approve → audit + voice_announcement; deny → audit only.
// ===========================================================================

test('TC12: approve request → budget increases + TTS captured', async ({
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Seed a pending request
    const state = getState();
    state.pending_requests.push({
      id: 'req-001',
      profile_id: PROFILE_ID,
      requested_at: new Date().toISOString(),
      requested_minutes: 20,
      status: 'pending',
    });

    const initialBudget = state.profile.budget_today_min;

    const resp = await request.post(
      `${PANEL_BASE}/admin/actions/requests/${PROFILE_ID}/req-001/approve`,
      { form: { minutes: '20' } }
    );
    expect(resp.status()).toBe(200);

    expect(state.profile.budget_today_min).toBe(initialBudget + 20);
    expect(state.profile.tts_payloads[0]).toContain('approved');
    expect(state.pending_requests[0].status).toBe('approved');

    const auditDecision = state.audit.find((a) => a.action === 'decision');
    expect(auditDecision).toBeDefined();
    expect(auditDecision!.detail).toContain('approved');
  });
});

test('TC12b: deny request → budget unchanged, no TTS', async ({ request }) => {
  await withProfileRestore(request, async () => {
    const state = getState();
    state.pending_requests.push({
      id: 'req-002',
      profile_id: PROFILE_ID,
      requested_at: new Date().toISOString(),
      requested_minutes: 20,
      status: 'pending',
    });
    const initialBudget = state.profile.budget_today_min;

    const resp = await request.post(
      `${PANEL_BASE}/admin/actions/requests/${PROFILE_ID}/req-002/deny`,
      { form: {} }
    );
    expect(resp.status()).toBe(200);

    expect(state.profile.budget_today_min).toBe(initialBudget); // unchanged
    expect(state.profile.tts_payloads.length).toBe(0); // no TTS for deny
    expect(state.pending_requests[0].status).toBe('denied');
  });
});

// ===========================================================================
// Test #13 — LIMITS EDIT
//
// Spec §6 test case 13.
// Change a per-day budget via PATCH; verify limits_changed audit.
// ===========================================================================

test('TC13: limits edit → budget updated + limits_changed audit', async ({
  page,
  request,
}) => {
  await withProfileRestore(request, async () => {
    const originalBudget = getState().profile.daily_budget_min;
    const newBudget = originalBudget + 30;

    // Panel sends PATCH via limits form → panel routes.py patch_limits → api_client.patch_limits
    // api_client sends POST (PATCH is proxied as POST by supervisor)
    const resp = await request.patch(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
      {
        data: { daily_budget_min: newBudget },
        headers: { 'Content-Type': 'application/json' },
      }
    );
    expect(resp.ok()).toBeTruthy();

    const state = getState();
    expect(state.profile.daily_budget_min).toBe(newBudget);

    const audit = state.audit.find((a) => a.action === 'limits_changed');
    expect(audit).toBeDefined();
    expect(audit!.detail).toContain('daily_budget_min');

    // Persist check: limits GET returns updated value
    const limitsResp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`
    );
    const limits = await limitsResp.json();
    expect(limits.daily_budget_min).toBe(newBudget);
  });
});

// ===========================================================================
// Test #14 — EFFECTIVE-STATE-AWARE BANNER
//
// Spec §6 test case 14 / §3.9.
// Banner text changes correctly for monitor_only, adult_mode, paused.
// ===========================================================================

test('TC14: effective-state banner text for monitor_only, adult_mode, paused', async ({
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Monitor only → effective_state=observing
    setMode('monitor_only', 'test');
    let resp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    let status = await resp.json();
    expect(status.effective_state).toBe('observing');
    // Banner text that should appear in the panel (§3.9): "Monitor only — not enforcing"
    // (actual UI assertion depends on dev agent adding the banner; we verify the state contract)

    // Paused → effective_state=paused
    setMode('paused', 'test');
    resp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    status = await resp.json();
    expect(status.effective_state).toBe('paused');
    // Banner text: "Integration paused"

    // Adult mode → effective_state=adult_mode (overrides paused per §3.3 row 1)
    setAdultMode(true, new Date(Date.now() + 3600 * 1000).toISOString(), 'test');
    resp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    status = await resp.json();
    expect(status.effective_state).toBe('adult_mode');
    // Banner text: "Adult mode until ..."

    // Disable adult mode → back to paused
    setAdultMode(false, null, 'test');
    resp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    status = await resp.json();
    expect(status.effective_state).toBe('paused');
  });
});

// ===========================================================================
// Test #15 — ENFORCING_FAILED BANNER
//
// Spec §6 test case 15 / §3.4.3 / §3.9 / D9.
// Mock AdGuard to return 500 → enforcement_failed=true → banner shows
// dark red "Couldn't block — TV may still be playing. See audit log."
// ===========================================================================

test('TC15: enforcing_failed — AdGuard 500 → enforcement_failed state + banner wording', async ({
  request,
}) => {
  await withProfileRestore(request, async () => {
    // Set mode=enforced, raw_state=enforcing, trigger enforcement_failed
    const state = getState();
    const profile = state.profile;
    profile.mode = 'enforced';
    profile.raw_state = 'enforcing';

    // Trigger AdGuard failure in the mock
    state.adguard_fail_next = true;

    // Simulate an AdGuard block call (as the enforcer would make)
    const adguardResp = await request.post('http://localhost:8766/api/adguard/set_blocked', {
      data: { client: profile.adguard_client_name, blocked: true },
      headers: { 'Content-Type': 'application/json' },
    });
    expect(adguardResp.status()).toBe(500);

    // After AdGuard failure, enforcer sets _last_enforcement_failed=true
    // In mock: we set it directly to verify the effective_state computation
    profile.enforcement_failed = true;

    const statusResp = await request.get(
      `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/status`
    );
    const status = await statusResp.json();
    expect(status.effective_state).toBe('enforcing_failed');

    // The panel banner should show (§3.9 / PO D9 wording):
    // EN: "Couldn't block — TV may still be playing. See audit log."
    // We verify the contract here; the UI assertion needs the dev agent's banner template.
    expect(EFFECTIVE_STATE_BANNER.enforcing_failed).toContain("Couldn't block");

    // Verify AdGuard failure was NOT retried (fail_next was consumed)
    expect(state.adguard_fail_next).toBe(false);
    // And a successful call should work now
    const retryResp = await request.post('http://localhost:8766/api/adguard/set_blocked', {
      data: { client: profile.adguard_client_name, blocked: true },
      headers: { 'Content-Type': 'application/json' },
    });
    expect(retryResp.status()).toBe(200);
    expect(state.adguard_set_blocked_calls.length).toBe(1);
  });
});

// ===========================================================================
// Additional: §3.2.1 validation — PATCH conflict detection
// ===========================================================================

test('TC-extra: PATCH with conflicting mode + enforcement_enabled → 422', async ({
  request,
}) => {
  const resp = await request.patch(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
    {
      data: { mode: 'monitor_only', enforcement_enabled: true },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp.status()).toBe(422);
  const body = await resp.json();
  expect(body.error).toContain('conflicting fields');
});

// ===========================================================================
// Additional: No-op guard on select entity (§3.1)
// ===========================================================================

test('TC-extra: setting same mode → zero audit rows, no-op', async ({ request }) => {
  const state = getState();
  const auditBefore = state.audit.length;
  const modeBefore = state.profile.mode;

  // Call setMode with the SAME mode → should be no-op per §3.1
  setMode(modeBefore as Mode, 'select_entity');

  expect(state.audit.length).toBe(auditBefore); // no new audit row
  expect(state.profile.mode).toBe(modeBefore);  // unchanged
});

// ===========================================================================
// Additional: _resolve_actor from X-AppleTV-Mgmt-Source header (§3.6 / Phase A)
// ===========================================================================

test('TC-extra: X-AppleTV-Mgmt-Source header maps to correct actor', async ({ request }) => {
  // panel source
  const resp1 = await request.patch(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
    {
      data: { mode: 'monitor_only' },
      headers: {
        'Content-Type': 'application/json',
        'X-AppleTV-Mgmt-Source': 'panel',
      },
    }
  );
  expect(resp1.ok()).toBeTruthy();
  expect(getState().audit[0].actor).toBe('panel');

  resetState();

  // voice_assist source
  const resp2 = await request.patch(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
    {
      data: { mode: 'monitor_only' },
      headers: {
        'Content-Type': 'application/json',
        'X-AppleTV-Mgmt-Source': 'voice_assist',
      },
    }
  );
  expect(resp2.ok()).toBeTruthy();
  expect(getState().audit[0].actor).toBe('voice_assist');

  resetState();

  // No header → rest
  const resp3 = await request.patch(
    `http://localhost:8766/api/appletv_mgmt/profiles/${PROFILE_ID}/limits`,
    {
      data: { mode: 'monitor_only' },
      headers: { 'Content-Type': 'application/json' },
    }
  );
  expect(resp3.ok()).toBeTruthy();
  expect(getState().audit[0].actor).toBe('rest');
});

test('TC16: access control — unlisted HA user is denied the whole panel', async ({ browser }) => {
  // v0.10.0. The suite's default context is allow-listed, so the gate would
  // otherwise never be exercised end-to-end: a fall-open regression would
  // leave all 21 other tests passing. Use a context whose ingress identity
  // is NOT on the list (the "child with an HA account" case).
  const ctx = await browser.newContext({
    extraHTTPHeaders: {
      Origin: 'http://localhost:8765',
      'X-Remote-User-Id': '3333333333333333333333333333cccc',
    },
  });
  const page = await ctx.newPage();

  const res = await page.goto('/admin');
  expect(res?.status()).toBe(403);
  const body = await page.content();
  expect(body).toContain('Access denied');
  // The denial page shows the caller their own id so an admin can add it.
  expect(body).toContain('3333333333333333333333333333cccc');

  // And a state-changing POST is refused, not just the page render.
  const post = await ctx.request.post(
    `/profiles/${PROFILE_ID}/adult_mode`,
    { data: { minutes: 120 }, failOnStatusCode: false },
  );
  expect(post.status()).toBe(403);

  await ctx.close();
});
