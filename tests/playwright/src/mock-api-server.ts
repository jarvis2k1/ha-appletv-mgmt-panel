/**
 * Minimal HTTP mock server that replaces the real appletv_mgmt REST API
 * and the HA WebSocket API for Playwright tests.
 *
 * Architecture:
 *   - Node http.createServer handles JSON requests to the integration REST API
 *     at /api/appletv_mgmt/*
 *   - The panel (FastAPI) is run in-process via a child_process.spawn of
 *     `uvicorn panel.app.main:create_app --factory` with env vars pointing
 *     to this mock server as HA_BASE_URL.
 *   - The mock server also serves the HA WS endpoint (/api/websocket) for
 *     the entity_registry discovery used by the Lovelace card (§3.8).
 *
 * Spec contracts validated here:
 *   §3.2.1 — POST /adult_mode {until} validation
 *   §3.6   — audit actor from X-AppleTV-Mgmt-Source header
 *   §4.3   — legacy switch entity writes -> mode_changed audit
 */

import * as http from 'http';
import { URL } from 'url';
import {
  getState,
  setMode,
  setAdultMode,
  addAuditEntry,
  profileSummary,
  computeEffectiveState,
  Mode,
} from './mock-state.js';

const MOCK_API_PORT = parseInt(process.env.MOCK_API_PORT || '8766', 10);

function jsonBody(req: http.IncomingMessage): Promise<Record<string, unknown>> {
  return new Promise((resolve, reject) => {
    let raw = '';
    req.on('data', (chunk) => (raw += chunk));
    req.on('end', () => {
      if (!raw) {
        resolve({});
        return;
      }
      try {
        resolve(JSON.parse(raw));
      } catch {
        reject(new Error('invalid JSON'));
      }
    });
  });
}

function send(
  res: http.ServerResponse,
  status: number,
  body: unknown
): void {
  const payload = JSON.stringify(body);
  res.writeHead(status, {
    'Content-Type': 'application/json',
    'Content-Length': Buffer.byteLength(payload),
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET,POST,PATCH,DELETE,OPTIONS',
    'Access-Control-Allow-Headers': 'Authorization,Content-Type,X-AppleTV-Mgmt-Source',
  });
  res.end(payload);
}

function resolveActor(req: http.IncomingMessage): string {
  const src = req.headers['x-appletv-mgmt-source'];
  if (src === 'panel') return 'panel';
  if (src === 'voice_assist') return 'voice_assist';
  return 'rest';
}

/**
 * Validate `POST /adult_mode {until}` per §3.2.1.
 * Returns null on success, error string on failure.
 */
function validateUntil(until: string): string | null {
  // Must be ISO 8601 parseable
  const dt = new Date(until);
  if (isNaN(dt.getTime())) return 'until must be ISO 8601 with timezone';

  // Must have explicit offset (Z or +HH:MM). A TZ-naive local string like
  // "2026-05-25T01:00" becomes midnight UTC in V8, which may look valid,
  // but spec says reject TZ-naive. We detect it by checking the string itself.
  const hasTz = /Z$|[+-]\d{2}:\d{2}$/.test(until.trim());
  if (!hasTz) return 'until must include a timezone offset';

  const now = new Date();
  if (dt <= now) return 'until must be in the future';

  const maxFuture = new Date(now.getTime() + 24 * 60 * 60 * 1000);
  if (dt > maxFuture) return 'until must be within 24 hours';

  return null;
}

export function createMockApiServer(): http.Server {
  const server = http.createServer(async (req, res) => {
    // CORS preflight
    if (req.method === 'OPTIONS') {
      res.writeHead(204, {
        'Access-Control-Allow-Origin': '*',
        'Access-Control-Allow-Methods': 'GET,POST,PATCH,DELETE,OPTIONS',
        'Access-Control-Allow-Headers': 'Authorization,Content-Type,X-AppleTV-Mgmt-Source',
      });
      res.end();
      return;
    }

    const url = new URL(req.url || '/', `http://localhost:${MOCK_API_PORT}`);
    const path = url.pathname;
    const state = getState();
    const p = state.profile;

    // ---- Health check ----
    if (path === '/api/appletv_mgmt/health' && req.method === 'GET') {
      send(res, 200, {
        domain: 'appletv_mgmt',
        version: '0.15.0',
        auth_required: false,
        profile_count: 1,
      });
      return;
    }

    // ---- Profiles list ----
    if (path === '/api/appletv_mgmt/profiles' && req.method === 'GET') {
      send(res, 200, [profileSummary(p)]);
      return;
    }

    // ---- Profile status ----
    const statusMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/status$/);
    if (statusMatch && req.method === 'GET') {
      send(res, 200, profileSummary(p));
      return;
    }

    // ---- Groups ----
    const groupsMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/groups$/);
    if (groupsMatch && req.method === 'GET') {
      send(res, 200, []);
      return;
    }

    // ---- Limits GET ----
    const limitsMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/limits$/);
    if (limitsMatch && req.method === 'GET') {
      send(res, 200, {
        id: p.id,
        display_name: p.display_name,
        mode: p.mode,
        enforcement_enabled: p.enforcement_enabled,
        daily_budget_min: p.daily_budget_min,
        grace_seconds: 60,
        adult_mode_duration_min: 120,
        warn_in_monitor_mode: false,
        voice_on_mode_change: false,
        tv_shutdown_target: p.tv_shutdown_target,
        tv_entity_id: p.tv_entity_id,
      });
      return;
    }

    // ---- Limits PATCH / POST (panel sends POST because supervisor proxy drops PATCH) ----
    if (limitsMatch && (req.method === 'PATCH' || req.method === 'POST')) {
      const actor = resolveActor(req);
      let body: Record<string, unknown>;
      try {
        body = await jsonBody(req);
      } catch {
        send(res, 400, { error: 'invalid JSON' });
        return;
      }

      // Conflict check: mode + enforcement_enabled with disagreeing values
      if ('mode' in body && 'enforcement_enabled' in body) {
        const modeImplied = body.mode === 'enforced';
        if (modeImplied !== body.enforcement_enabled) {
          send(res, 422, { error: 'conflicting fields: mode and enforcement_enabled' });
          return;
        }
      }

      // Validate mode
      if ('mode' in body) {
        const newMode = body.mode as string;
        if (!['enforced', 'monitor_only', 'paused'].includes(newMode)) {
          send(res, 422, { error: 'mode must be one of: enforced, monitor_only, paused' });
          return;
        }
        setMode(newMode as Mode, actor);
      } else if ('enforcement_enabled' in body) {
        // Legacy PATCH key — translate per §4.4
        const newMode: Mode = body.enforcement_enabled ? 'enforced' : 'monitor_only';
        setMode(newMode, actor);
      }

      // Other fields
      if ('daily_budget_min' in body && typeof body.daily_budget_min === 'number') {
        const oldBudget = p.daily_budget_min;
        p.daily_budget_min = body.daily_budget_min;
        addAuditEntry(
          'limits_changed',
          `daily_budget_min: ${oldBudget} → ${p.daily_budget_min}`,
          actor
        );
      }

      if ('tv_shutdown_target' in body) {
        const oldTarget = p.tv_shutdown_target;
        const newTarget = (body.tv_shutdown_target === '' ? null : body.tv_shutdown_target) as string | null;
        p.tv_shutdown_target = newTarget;
        addAuditEntry(
          'tv_shutdown_target_changed',
          `${oldTarget || 'none'} → ${newTarget || 'none'}`,
          actor
        );
      }

      send(res, 200, { ok: true, mode: p.mode });
      return;
    }

    // ---- Adult mode POST ----
    const adultModeMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/adult_mode$/);
    if (adultModeMatch && req.method === 'POST') {
      const actor = resolveActor(req);
      let body: Record<string, unknown>;
      try {
        body = await jsonBody(req);
      } catch {
        send(res, 400, { error: 'invalid JSON' });
        return;
      }

      // v0.22.0 — POST {minutes: 0} is an explicit disable, mirroring the
      // integration. Supervisor's core proxy forwards only GET and POST, so
      // an add-on can never reach the DELETE handler below; without this
      // path, cancelling an adult-mode override is unreachable from the
      // panel. Checked before the both-fields validator so a bare
      // {minutes: 0} short-circuits.
      if (body.minutes === 0 && !('until' in body)) {
        const actorOff = resolveActor(req);
        setAdultMode(false, null, actorOff);
        send(res, 200, { adult_mode_active: false });
        return;
      }

      // §3.2.1: both minutes and until → 422
      if ('minutes' in body && 'until' in body) {
        send(res, 422, {
          error: 'exactly one of minutes or until must be provided',
          code: 'invalid_payload',
        });
        return;
      }

      let untilIso: string;

      if ('until' in body) {
        const until = body.until as string;
        if (typeof until !== 'string') {
          send(res, 422, { error: 'until must be ISO 8601 with timezone', code: 'invalid_payload' });
          return;
        }
        const err = validateUntil(until);
        if (err) {
          send(res, 422, { error: err, code: 'invalid_payload' });
          return;
        }
        untilIso = new Date(until).toISOString();
      } else {
        const minutes = typeof body.minutes === 'number' ? body.minutes : 120;
        untilIso = new Date(Date.now() + minutes * 60 * 1000).toISOString();
      }

      setAdultMode(true, untilIso, actor);
      send(res, 200, {
        adult_mode_active: true,
        adult_mode_until: untilIso,
      });
      return;
    }

    // ---- Adult mode DELETE ----
    if (adultModeMatch && req.method === 'DELETE') {
      const actor = resolveActor(req);
      setAdultMode(false, null, actor);
      send(res, 200, { adult_mode_active: false });
      return;
    }

    // ---- Extension POST ----
    const extMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/extension$/);
    if (extMatch && req.method === 'POST') {
      const actor = resolveActor(req);
      let body: Record<string, unknown>;
      try {
        body = await jsonBody(req);
      } catch {
        send(res, 400, { error: 'invalid JSON' });
        return;
      }
      const minutes = typeof body.minutes === 'number' ? body.minutes : 15;
      p.extension_minutes_today += minutes;
      p.budget_today_min += minutes;
      p.remaining_today_min = Math.max(0, p.remaining_today_min + minutes);
      addAuditEntry('extension', `${minutes > 0 ? '+' : ''}${minutes}m`, actor);
      // TTS stub: record a fake announcement
      if (minutes > 0) {
        p.tts_payloads.push(`Extension granted: +${minutes} minutes`);
        addAuditEntry('voice_announcement', `+${minutes}m`, actor);
      }
      send(res, 200, {
        extension_minutes_today: p.extension_minutes_today,
        budget_today_min: p.budget_today_min,
      });
      return;
    }

    // ---- Requests list ----
    const requestsMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/requests$/);
    if (requestsMatch && req.method === 'GET') {
      const status = url.searchParams.get('status');
      const filtered = status
        ? state.pending_requests.filter((r) => r.status === status)
        : state.pending_requests;
      send(res, 200, filtered);
      return;
    }

    // ---- Request decide POST ----
    const decideMatch = path.match(/^\/api\/appletv_mgmt\/requests\/([^/]+)\/decide$/);
    if (decideMatch && req.method === 'POST') {
      const requestId = decideMatch[1];
      const actor = resolveActor(req);
      let body: Record<string, unknown>;
      try {
        body = await jsonBody(req);
      } catch {
        send(res, 400, { error: 'invalid JSON' });
        return;
      }
      const approve = body.approve as boolean;
      const req_ = state.pending_requests.find((r) => r.id === requestId);
      if (!req_) {
        send(res, 404, { error: 'request not found' });
        return;
      }
      req_.status = approve ? 'approved' : 'denied';
      const minutes = (body.minutes as number) ?? req_.requested_minutes;
      if (approve) {
        p.extension_minutes_today += minutes;
        p.budget_today_min += minutes;
        p.remaining_today_min = Math.max(0, p.remaining_today_min + minutes);
        p.tts_payloads.push(`Request approved: +${minutes} minutes`);
        addAuditEntry('decision', `approved ${requestId} +${minutes}m`, actor);
        addAuditEntry('voice_announcement', `approved ${minutes}m`, actor);
      } else {
        addAuditEntry('decision', `denied ${requestId}`, actor);
      }
      send(res, 200, { ok: true, status: req_.status });
      return;
    }

    // ---- Actions (audit log) GET ----
    const actionsMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/actions$/);
    if (actionsMatch && req.method === 'GET') {
      const limitParam = url.searchParams.get('limit');
      const limit = limitParam ? parseInt(limitParam, 10) : 20;
      send(res, 200, {
        profile_id: p.id,
        count: state.audit.length,
        limit,
        actions: state.audit.slice(0, limit),
      });
      return;
    }

    // ---- Events GET (activity page) ----
    const eventsMatch = path.match(/^\/api\/appletv_mgmt\/profiles\/([^/]+)\/events$/);
    if (eventsMatch && req.method === 'GET') {
      send(res, 200, { events: [] });
      return;
    }

    // ---- AdGuard mock (for enforcing_failed test) ----
    if (path === '/api/adguard/set_blocked' && req.method === 'POST') {
      const body = await jsonBody(req);
      if (state.adguard_fail_next) {
        state.adguard_fail_next = false;
        send(res, 500, { error: 'AdGuard mock failure' });
        return;
      }
      state.adguard_set_blocked_calls.push({
        client: body.client as string,
        blocked: body.blocked as boolean,
      });
      send(res, 200, { ok: true });
      return;
    }

    // ---- HA WebSocket stub (for entity_registry discovery) ----
    // The panel doesn't use WS directly — only the Lovelace card does.
    // We surface a simple stub that returns entity registry entries.
    if (path === '/api/websocket' || path === '/api/ws') {
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(
        JSON.stringify({
          entities: [
            {
              entity_id: `select.${p.id}_mode`,
              unique_id: `${p.id}_mode`,
              platform: 'appletv_mgmt',
            },
            {
              entity_id: `switch.${p.id}_adult_mode`,
              unique_id: `${p.id}_adult_mode`,
              platform: 'appletv_mgmt',
            },
            {
              entity_id: `switch.${p.id}_enforcement_enabled`,
              unique_id: `${p.id}_enforcement_enabled`,
              platform: 'appletv_mgmt',
              disabled_by: 'integration',  // default_disabled=True per §4.3
            },
            {
              entity_id: `sensor.${p.id}_effective_state`,
              unique_id: `${p.id}_effective_state`,
              platform: 'appletv_mgmt',
            },
          ],
        })
      );
      return;
    }

    // 404 fallback
    send(res, 404, { error: `mock: no handler for ${req.method} ${path}` });
  });

  return server;
}

let _mockApiServer: http.Server | null = null;

export async function startMockApiServer(): Promise<void> {
  return new Promise((resolve, reject) => {
    _mockApiServer = createMockApiServer();
    _mockApiServer.listen(MOCK_API_PORT, '127.0.0.1', () => {
      console.log(`[mock-api] listening on http://127.0.0.1:${MOCK_API_PORT}`);
      resolve();
    });
    _mockApiServer.on('error', reject);
  });
}

export async function stopMockApiServer(): Promise<void> {
  return new Promise((resolve) => {
    if (!_mockApiServer) {
      resolve();
      return;
    }
    _mockApiServer.close(() => {
      _mockApiServer = null;
      resolve();
    });
  });
}

export { MOCK_API_PORT };
