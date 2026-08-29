/**
 * In-memory state for the mock HA + appletv_mgmt integration.
 *
 * A single mutable singleton shared across the mock HTTP server and all tests.
 * Tests reset via `resetMockState()` in `beforeEach`.
 *
 * Spec refs:
 *   §3.1 — select.<profile>_mode (three options)
 *   §3.2 — adult_mode switch
 *   §3.3 — effective_state sensor (10 states)
 *   §3.6 — audit log + actor field
 *   §3.9 — panel banner / mode pill contracts
 */

export type Mode = 'enforced' | 'monitor_only' | 'paused';

export type EffectiveState =
  | 'adult_mode'
  | 'paused'
  | 'observing'
  | 'observing_warn'
  | 'observing_over_budget'
  | 'ok'
  | 'warning'
  | 'grace'
  | 'enforcing'
  | 'enforcing_failed';

export type RawState = 'ok' | 'warning' | 'grace' | 'enforcing';

export interface AuditEntry {
  at: string;          // ISO timestamp
  action: string;
  detail: string;
  actor: string | null;
  bundle_id?: string;
}

export interface MockProfile {
  id: string;
  display_name: string;
  apple_tv_entity_id: string;
  adguard_client_name: string;
  mode: Mode;
  adult_mode_active: boolean;
  adult_mode_until: string | null;  // ISO UTC
  enforcement_enabled: boolean;     // legacy mirror of mode === 'enforced'
  tv_shutdown_target: string | null;
  tv_entity_id: string | null;
  // budget / usage
  daily_budget_min: number;
  used_today_min: number;
  remaining_today_min: number;
  budget_today_min: number;
  extension_minutes_today: number;
  // state machine
  raw_state: RawState;
  enforcement_failed: boolean;
  // TTS capture
  tts_payloads: string[];
}

export interface MockServerState {
  profile: MockProfile;
  adguard_set_blocked_calls: { client: string; blocked: boolean }[];
  adguard_fail_next: boolean;   // when true, next block call returns 500
  apple_tv_state: 'on' | 'off' | 'unavailable';
  apple_tv_turn_off_calls: number;
  apple_tv_turn_off_fail: boolean;  // force turn_off to fail-to-verify
  audit: AuditEntry[];
  pending_requests: PendingRequest[];
}

export interface PendingRequest {
  id: string;
  profile_id: string;
  requested_at: string;
  requested_minutes: number;
  status: 'pending' | 'approved' | 'denied';
}

const DEFAULT_PROFILE_ID = 'living_room';

function makeDefaultProfile(): MockProfile {
  return {
    id: DEFAULT_PROFILE_ID,
    display_name: 'Living Room',
    apple_tv_entity_id: 'media_player.living_room_apple_tv',
    adguard_client_name: 'living_room',
    mode: 'enforced',
    adult_mode_active: false,
    adult_mode_until: null,
    enforcement_enabled: true,
    tv_shutdown_target: 'media_player.living_room_apple_tv',
    tv_entity_id: 'media_player.living_room_apple_tv',
    daily_budget_min: 90,
    used_today_min: 30,
    remaining_today_min: 60,
    budget_today_min: 90,
    extension_minutes_today: 0,
    raw_state: 'ok',
    enforcement_failed: false,
    tts_payloads: [],
  };
}

let _state: MockServerState = {
  profile: makeDefaultProfile(),
  adguard_set_blocked_calls: [],
  adguard_fail_next: false,
  apple_tv_state: 'on',
  apple_tv_turn_off_calls: 0,
  apple_tv_turn_off_fail: false,
  audit: [],
  pending_requests: [],
};

export function getState(): MockServerState {
  return _state;
}

export function resetMockState(): void {
  _state = {
    profile: makeDefaultProfile(),
    adguard_set_blocked_calls: [],
    adguard_fail_next: false,
    apple_tv_state: 'on',
    apple_tv_turn_off_calls: 0,
    apple_tv_turn_off_fail: false,
    audit: [],
    pending_requests: [],
  };
}

/**
 * Compute the effective state from the current mock profile fields.
 * Mirrors §3.3 precedence rules exactly.
 */
export function computeEffectiveState(p: MockProfile): EffectiveState {
  // Row 1: adult_mode wins over everything
  if (p.adult_mode_active) return 'adult_mode';

  // Row 2: paused
  if (p.mode === 'paused') return 'paused';

  // monitor_only rows (3-5)
  if (p.mode === 'monitor_only') {
    if (p.raw_state === 'ok') return 'observing';
    if (p.raw_state === 'warning') return 'observing_warn';
    return 'observing_over_budget'; // grace or enforcing in monitor mode
  }

  // enforced rows (6-10)
  if (p.raw_state === 'ok') return 'ok';
  if (p.raw_state === 'warning') return 'warning';
  if (p.raw_state === 'grace') return 'grace';
  // enforcing
  if (p.enforcement_failed) return 'enforcing_failed';
  return 'enforcing';
}

export function addAuditEntry(
  action: string,
  detail: string,
  actor: string | null = null
): void {
  _state.audit.unshift({
    at: new Date().toISOString(),
    action,
    detail,
    actor,
  });
}

export function setMode(newMode: Mode, actor: string): void {
  const p = _state.profile;
  const oldMode = p.mode;
  if (oldMode === newMode) return; // no-op guard per §3.1
  p.mode = newMode;
  p.enforcement_enabled = newMode === 'enforced';
  addAuditEntry('mode_changed', `${oldMode} → ${newMode}`, actor);
}

export function setAdultMode(active: boolean, untilIso: string | null, actor: string): void {
  const p = _state.profile;
  p.adult_mode_active = active;
  p.adult_mode_until = untilIso;
  addAuditEntry(
    active ? 'adult_mode_on' : 'adult_mode_off',
    active ? (untilIso ? `until ${untilIso}` : 'indefinite') : 'disabled',
    actor
  );
}

export function profileSummary(p: MockProfile): Record<string, unknown> {
  return {
    id: p.id,
    display_name: p.display_name,
    apple_tv_entity_id: p.apple_tv_entity_id,
    mode: p.mode,
    enforcement_enabled: p.enforcement_enabled,
    adult_mode_active: p.adult_mode_active,
    adult_mode_until: p.adult_mode_until,
    tv_shutdown_target: p.tv_shutdown_target,
    state: p.raw_state,
    effective_state: computeEffectiveState(p),
    enforcement_failed: p.enforcement_failed,
    used_today_min: p.used_today_min,
    remaining_today_min: p.remaining_today_min,
    budget_today_min: p.budget_today_min,
    extension_minutes_today: p.extension_minutes_today,
    daily_budget_min: p.daily_budget_min,
    current_bundle_id: null,
    current_group: null,
    current_session_started_at: null,
    current_session_duration_min: null,
    active_quiet_window: null,
  };
}
