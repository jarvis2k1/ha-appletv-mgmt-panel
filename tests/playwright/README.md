# Playwright Test Suite — AppleTV Mgmt Panel v0.6.0

Integration tests for the panel addon's UI flows. Covers all 15 test cases
from spec v2.2 §6, plus additional contract-validation tests.

## Quick start (mock mode, no hardware)

```bash
cd tests/playwright
npm ci
npx playwright install --with-deps chromium
npm test
```

Mock mode requires:
- Node 22+
- Python 3.11+ with `uvicorn` and panel deps installed:
  ```bash
  pip install -r ../../panel/requirements/base.txt uvicorn
  ```

The suite spins up two local servers automatically:
1. **Mock API server** (`http://127.0.0.1:8766`) — replaces the real
   `appletv_mgmt` REST API + AdGuard + Apple TV.
2. **Panel app** (`http://127.0.0.1:8765`) — the real FastAPI app
   pointed at the mock API via `HA_BASE_URL` env var.

Both servers start in `globalSetup` and stop in `globalTeardown`.
Tests reset mock state in `beforeEach` so they're fully isolated.

## HW-in-loop mode (optional, requires a live HA host)

```bash
HA_TOKEN=<long-lived-token> npm test -- --hw-in-loop
```

HW-in-loop mode:
- Points at the real HA (set `HA_HW_URL`; default `http://homeassistant.local:8123`)
- Uses real AdGuard, real Apple TV, real Sonos
- Skips destructive tests (no actual budget wipes, no actual blocks)
- Every test wraps its body in `withProfileRestore()` — reads profile
  state before test, restores it in a `try/finally` on exit (spec R2)
- Requires `HA_TOKEN` env var (a long-lived HA token)

HW-in-loop is NOT run in CI. It's a manual local-only flow.

## What's mocked

| Component | Mock implementation |
|---|---|
| **HA REST API** (`/api/appletv_mgmt/*`) | In-memory Node HTTP server in `mock-api-server.ts`. Handles full CRUD for profiles, limits (PATCH/GET), adult_mode (POST/DELETE), extensions, requests, audit actions. |
| **AdGuard** | `state.adguard_fail_next = true` makes the next block call return 500 (triggers `enforcing_failed` path). Call count tracked in `state.adguard_set_blocked_calls`. |
| **Apple TV** | `state.apple_tv_state` and `state.apple_tv_turn_off_calls` — no real media player called. `state.apple_tv_turn_off_fail` forces turn_off verification to fail. |
| **Sonos / TTS** | `state.profile.tts_payloads` array captures what would have been spoken. No audio actually plays. |
| **HA WebSocket** | A minimal JSON endpoint at `/api/ws` returns entity registry entries (select.mode, switch.adult_mode, switch.enforcement_enabled, sensor.effective_state). Used for entity discovery assertions. |

## What the contracts come from

- **§3.1** — `select.<profile>_mode` entity (3 options: enforced / monitor_only / paused)
- **§3.2** — `switch.<profile>_adult_mode` + POST /adult_mode validation
- **§3.2.1** — Full validation table for `{until}` datetime picker
- **§3.3** — 10 effective states, precedence table
- **§3.4** — `policy.should_act()` pure function
- **§3.6** — Audit log actor field + `X-AppleTV-Mgmt-Source` header
- **§3.7** — Voice rules (TTS captured, not played)
- **§3.9** — Panel banner wording (D9)
- **§4.3** — Legacy switch → mode_changed audit via switch_entity actor

## Test cases

| # | ID | Description |
|---|---|---|
| 1 | TC01 | Bug repro: toggle enforcement switch → adult_mode UNCHANGED, select.mode + banner correct |
| 2 | TC02 | Fresh panel: legacy switch hidden (default_disabled), mode pill from select entity |
| 3 | TC03 | Legacy enforcement switch sync → audit shows mode_changed |
| 4 | TC04 | Automation via switch entity → select.mode transitions within 2s |
| 5 | TC05 | PATCH legacy `enforcement_enabled` key → mode changes, actor=rest |
| 6 | TC06 | Dashboard renders + all 10 effective states computed correctly |
| 7 | TC07 | Mode change via REST → audit row appears, actor=panel |
| 8 | TC08 | Adult mode enable/disable round trip |
| 9 | TC09 | Adult mode until-picker: 2h future → UTC ISO posted correctly |
| 10 | TC10 | Adult mode until-picker: past datetime → 422 in UI + TZ-naive → 422 |
| 11 | TC11 | Extension buttons: +15/+30/+60/-15 correct + TTS captured for positive |
| 12 | TC12 | Pending request approve → budget increases + TTS; deny → unchanged |
| 13 | TC13 | Limits edit: budget change → limits_changed audit, persists across reload |
| 14 | TC14 | Effective-state banner: monitor_only/paused/adult_mode text correct |
| 15 | TC15 | enforcing_failed: AdGuard 500 → dark red banner "Couldn't block..." |

Plus extra tests: PATCH conflict 422, no-op mode guard, actor header mapping.

## Where to add `data-test-id` attributes

The test suite currently uses ARIA roles + visible text where the dev agent
hasn't yet added `data-test-id`. Once the mode pill + effective-state banner
are added (Phase D), add these attributes:

| Template | Where | `data-test-id` |
|---|---|---|
| `fragments/state.html` | Mode pill element | `data-test-id="mode-pill"` |
| `fragments/state.html` | Effective-state banner | `data-test-id="effective-state-banner"` |
| `fragments/state.html` | Banner text span | `data-test-id="banner-text"` |
| `pages/dashboard.html` | Profile section | `data-test-id="profile-section-{id}"` |
| `fragments/actions.html` | Each audit row | `data-test-id="audit-row"` |
| `fragments/actions.html` | Actor chip | `data-test-id="audit-actor"` |

Update the test selectors in `src/suite.spec.ts` accordingly once the dev
agent ships the templates.

## CI

Mock-mode tests run in CI on every push/PR. See
`.github/workflows/test.yml` (the `playwright` job).

HW-in-loop is NOT in CI — Pi is not accessible from GitHub runners.
