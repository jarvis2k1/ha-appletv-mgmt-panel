# Changelog

## 0.14.0 — one budget for everything

Limits → Per-group budgets gains **One budget for everything** (needs
integration v0.25.0). When ticked, the category caps are switched off: only the
daily budget counts, there are no category warnings, and extra time always goes
to the daily budget. The caps stay stored for switching back.

## 0.13.0 — label for unreported apps

Integration v0.24.0 books time to `tv.input` when the TV shows the Apple TV's
(or the console's) input but no app is reported — typically an Apple TV game.
The dashboard showed it as "Input"; it now reads **"Unreported app"**.

## 0.12.0 — Xbox status tile

The Xbox is a *secondary* device on the profile: its time is folded into the
`gaming` category along with everything else, so the dashboard could show
"gaming 24/30 min" with no way to tell how much of that was the console.

The new tile answers the two questions a parent actually asks — **is it on
right now**, and **how much of today's gaming was it** — plus whether the
internet-access switch currently allows it.

### Added

- `app/xbox.py`: pure helpers (`find_xbox_device`, `is_on`,
  `internet_allowed`, `xbox_minutes_today`, `gaming_share`) so the
  arithmetic is testable without HA, an integration, or a browser.
- `GET /admin/fragments/xbox/{profile_id}` + `fragments/xbox.html`,
  polled every 15s on the dashboard.

### Notes

- **Config-driven.** The console is located by `device_kind`, not a
  hardcoded entity id, and both entities come from the profile's
  `secondary_devices`. A profile without an Xbox renders nothing.
- **Degrades honestly.** An unavailable tracker reads as *off* rather than
  claiming the console is running; an unreadable switch reads *unknown*
  rather than implying "blocked". Share is omitted entirely when no gaming
  has happened — `0%` would read as "the console sat idle" when the truth is
  nobody gamed at all.
- Reuses the existing `.tv-row` layout and `badge-ok`/`badge-block`/
  `badge-muted` vocabulary; the only new CSS groups `.xbox-tile` with
  `.tv-remote` so the two cards cannot drift apart.

## 0.11.0 — follow integration v0.22.0's authenticated API

Integration v0.22.0 removed its home-grown `api_key` and now requires Home
Assistant's own authentication. This addon declares `homeassistant_api: true`,
so the Supervisor proxy injects valid HA auth for our `SUPERVISOR_TOKEN` —
verified against HA Core's own endpoints.

### Changed

- The integration client now **always** sends the `SUPERVISOR_TOKEN`. The old
  code did `token = cfg.api_key or cfg.supervisor_token`, preferring the
  integration key whenever one was set — exactly backwards against an
  authenticated API, since HA Core rejects that key and every request would
  401.
- Retired the `api_key` addon option and the `PanelConfig.api_key` field.
- The startup warning about an api_key mismatch is replaced by one about a
  missing `SUPERVISOR_TOKEN`, which is now the only way auth can fail.

## 0.10.0 — per-user access control

The panel is the control surface for a child's screen time, so "who may open
it" is a different question from "who may reconfigure the smart home". HA's
ingress gate cannot express that: `panel_admin: true` means admins only,
`false` means every logged-in user — including the child whose limits this
panel sets.

v0.10.0 therefore declares `panel_admin: false` and enforces its own
allow-list of Home Assistant user ids, read from the `X-Remote-User-Id`
header that HA's ingress proxy injects. A non-admin parent can now be granted
the panel without being handed full Home Assistant admin, and a child with an
HA account still cannot reach it.

### Added

- Addon option `allowed_user_ids` (list of HA user ids).
- `app/access.py`: `normalize_allowlist()`, `is_allowed()`, `denial_page()`.
- Enforced as FastAPI middleware so it covers every path — pages, htmx
  fragments, POST actions and `/static` alike — instead of relying on each
  route to remember.

### Security

- **Fail-closed:** an empty allow-list denies everyone rather than falling
  open to "any HA user", which would reintroduce the very hole this closes.
  The 403 page shows callers their own user id so an admin can paste it into
  the addon options — self-service setup without a lockout.
- The addon publishes no host port, so ingress is the only way in and the
  identity headers cannot be spoofed from the LAN.

## 0.9.2 — native TV watching ("Live TV")

### Added

- **Friendly names for the integration's v0.21.0 native-TV tracking.** The
  synthetic `tv.native` bundle renders as **Live TV** in Activity/Analytics, and
  the new `linear_tv` category renders as **Live TV** wherever category budgets
  are shown (Groups + Limits). Kept in sync by hand with the integration's
  display maps.

## 0.9.1 — 2026-07-04 (fix: cached CSS made the v0.9.0 redesign look broken)

### Fixed

- **The v0.9.0 page redesigns rendered unstyled after deploy** — the new summary
  tiles, day-nav, and collapsible-limits markers appeared as bare stacked text.
  Root cause: static assets (`/static/css/app.css`, `htmx.min.js`) are served
  with no `cache-control`, so the ingress iframe kept serving the *previous*
  release's stylesheet — the new class names had no rules. (The v0.6.1 no-store
  fix covered rendered HTML only, not `/static/`.) Fix: asset URLs are now
  version-stamped (`?v={{ version }}`), so every release busts the cache. A
  one-time hard refresh clears the already-cached copy; future deploys are
  automatic.

### Changed

- **Friendlier app names** in Activity/Analytics: a curated map renders `Xbox`,
  `Netflix`, `YouTube`, `Disney+`, `Prime Video`, `Plex`, `Jellyfin`, etc.
  instead of raw bundle tails (`console`, `disneyplus`); unknown apps fall back
  to a capitalized segment (`smartglass` → `Smartglass`).

## 0.9.0 — 2026-07-04 (Activity / Analytics / Limits brought up to the glance-first idiom)

### Changed

- **Activity page redesigned.** The filter strip is now a **day navigator** — `‹` / `›` arrows step one day at a time (`›` disables once you're on today), the date picker still auto-submits, and the redundant "Refresh" button is gone (both controls already reload on change). Below it, a **day-summary strip** (Total / Sessions / Longest / Active window) appears only when the day has events. The session table keeps every column and the mini-bar; the App cell drops its second muted bundle-id line in favor of a `title=` tooltip on the app name (same info, less noise). Empty state now points at the day navigator.
- **Analytics page redesigned.** The 4th stat tile was "Daily budget" — that's a *config* value, not an analytics one — so it's replaced with **"Days over budget"** (count of days in range that blew past the budget; turns red when > 0). The budget is still shown in the chart legend, so nothing's lost. On the 30- and 90-day ranges the chart gains a `chart-dense` modifier that hides the unreadable per-bar minute labels (the hover tooltip still carries each day's value); the 7-day view is unchanged. Top-apps ranking untouched.
- **Limits page restructured into collapsible sections.** The long expert form's four blocks (Daily budget / Per-group budgets / Quiet windows / Other settings) are now `<details>` sections with a one-line helper under each summary — Daily budget starts open, the rest collapsed. Everything stays inside the single existing `<form>`, so **inputs in a closed section still submit** and every form-field name is byte-identical to v0.8 (the bracketed-name parser depends on this — verified against the git-HEAD baseline). The Save button block is now sticky at the bottom of each profile card so it stays reachable on the long form.
- Shared: the `.filter-bar` is restyled as a quiet card-less strip with dashboard-style uppercase labels. **Page structure + CSS + two small route-context additions only** — no API/fragment contract changes, no new endpoints, all form actions byte-identical. Verified with the 8-test panel suite, Jinja render smokes (day-nav/summary/tooltip on Activity; chart-dense + days-over on Analytics; details count + form-field-name identity on Limits), and `py_compile` on routes.py.

## 0.8.0 — 2026-07-04 (glance-first dashboard layout)

### Changed

- **Dashboard layout redesigned** (user request: "much cleaner and better sorted"). Was one long flat column where every card weighed the same; now:
  - **Status hero** (full width, accented): state badge + mode pill + playing-now with a live pulse dot, a **new daily-budget progress bar** (the main budget finally has a bar, not just text — uses the *effective* budget so it agrees with the numbers after a "+30m"), and the controls (Add minutes / Adult mode) in a labeled cluster on the right. One row on desktop, stacks with a divider on mobile.
  - **Two-column grid** below on desktop: *Today by category* | *TV remote*, then *Pending requests* | *Activity*. The whole dashboard fits ~one screen (was 3+ screens of scrolling). Collapses to one column ≤900 px.
  - Secondary devices (unified room profile) show as a `+ device_tracker.xbox` chip in the profile header.
  - Category labels prettified (`tv_shows` → "TV shows"); empty states restyled as quiet one-liners; section headings normalized ("Activity", "Today by category").
- **`enforcing_failed` banner is now English with a working link** ("Couldn't block — the device may still be playing → See activity log"), replacing the German "Sperre fehlgeschlagen" whose `/activity` link 404'd behind ingress (readiness-audit P1).
- All fragment URLs, poll triggers, and form actions are byte-identical to v0.7 — this is page structure + CSS only. Verified with live browser preview against a mock HA API (desktop + mobile screenshots), the 8-test panel suite, and a Jinja render smoke covering the failed-banner and grid paths.

## 0.7.2 — 2026-07-04 (no abandoned coroutines on failed actions)

### Fixed

- **"RuntimeWarning: coroutine ... was never awaited" on every failed action.** `_perform_action` took the action and the success-fragment renderer as ALREADY-CREATED coroutines (`client.set_mode(...)`, `frag_state(request, profile_id)`), so every error path abandoned the success coroutine un-awaited (CSRF rejection additionally abandoned the action coroutine) — spamming the RuntimeWarning into the addon log on each upstream/network error and into the `tests/panel` warning output. `_perform_action` now takes zero-arg callables (`lambda: client.set_mode(...)`) and only calls+awaits them on the path that needs them. All 7 action handlers updated (adult enable/disable, mode change, request approve/deny, extension, TV remote). No behavior change on the success path.

### Tests

- Regression guard in `tests/panel/test_error_visibility.py`: failed actions (upstream 5xx and CSRF rejection) must not emit a "never awaited" RuntimeWarning after a forced GC pass.

## 0.7.1 — 2026-07-04 (action error banners actually show; escape them)

### Fixed

- **Every action error banner was invisible** (adversarial review 2026-06-28). Action handlers return error fragments with real error status codes (`_action_error_fragment` → 503, CSRF guard → 403, invalid Limits input → 422, upstream save failure → 4xx/5xx passthrough), but the vendored htmx 2.0.4 default `responseHandling` is `{code:'[45]..', swap:false}` — 4xx/5xx responses are **never swapped into the DOM**. So every failed action (upstream error, network error, CSRF rejection) silently did nothing, contradicting the "errors surface visibly" P0 guarantee in routes.py. Fix: global `htmx:beforeSwap` handler in `base.html` sets `shouldSwap = true` (and `isError = false`) for status ≥ 400, so the error fragments render in the swap target as designed. Status codes stay semantically correct — no 200-masking.

### Security

- **Escaped all error-fragment interpolations** — coupled to the fix above: once error fragments become visible, their raw f-string interpolations become a live reflected-XSS surface. `_action_error_fragment` now escapes `message` AND `refresh_url` centrally (callers pass raw values; the `act_tv` unknown-action pre-escape was removed to avoid double-escaping). Audited and escaped the rest of the hand-built HTML in routes.py: `act_mode_change`'s `{mode!r}`, the Limits handlers' `{err}`/`{detail}` (upstream response body!) / network-error `{exc}`, `_render_one_profile_section`'s reload error, and the (already-visible) offline banners in the state/groups/requests/actions/tv_remote fragments.

### Tests

- New Python test suite `tests/panel/` (FastAPI via httpx `ASGITransport`, no server): upstream 5xx → banner swaps with retry button; CSRF rejection → visible 403 banner; `<script>` in a failing action's input renders escaped (mode change + TV action + Limits upstream detail); regression guard that `base.html` keeps the `htmx:beforeSwap` ≥ 400 override.

## 0.7.0 — 2026-06-28 (TV remote card on the Dashboard)

### Added

- **TV remote controls on the Dashboard** (user request: "add on the dashboard for the TV remote controls for volume, channel, etc"). A new per-profile "TV remote" card, shown only when the profile has a `tv_shutdown_target` configured (config-driven — no hardcoded entity):
  - **Volume**: debounced slider (posts on release, live % readout while dragging) + −/+ step buttons + mute toggle (reads the live mute state and flips it).
  - **Channel**: CH −/+ via `media_previous_track`/`media_next_track` (the channel keys on a `device_class: tv` Samsung; effective on the TV tuner source).
  - **Source**: dropdown built from the TV's live `source_list` (TV / HDMI1 / HDMI2-DVI / SCART), posts on change.
  - **Power**: "Turn off TV" with an `hx-confirm` guard. Deliberately **no turn-on** — the encrypted-protocol Samsung cannot be powered on over the network (no WoL); when the TV is off the card explains that instead of showing dead controls.
- Plumbing: `api_client` gains HA-Core API methods (`get_entity_state`, `call_service`) on a **dedicated client that always authenticates with the SUPERVISOR_TOKEN** — the shared client prefers the integration `api_key`, which HA Core would reject. Uses the `homeassistant_api: true` grant the addon already had. New routes: `GET /admin/fragments/tv_remote/{profile_id}` + `POST /admin/actions/tv/{profile_id}/{action}` (allowlisted actions; volume clamped 0–100; unknown actions rejected; same `_perform_action` CSRF + error-banner path as every other panel action). Card auto-refreshes every 15 s and after each action.

## 0.6.1 — 2026-06-20 (no-store: new profiles show on a plain refresh)

### Fixed

- **A newly-added profile (e.g. a second device — Xbox) didn't appear until the browser cache was cleared.** The panel renders inside an HA ingress **iframe**; the dashboard HTML carried no cache headers, so the browser reused the cached iframe document. A normal HA page refresh reloads the SPA shell but not the cached iframe, so the new profile section stayed invisible (the htmx fragments auto-refresh per-profile, but the *list of profile sections* only comes from the full-page HTML). Live-reported 2026-06-20: Xbox profile created via the integration config flow, served correctly by the panel server (verified: 2 `profile-section`s in the rendered HTML) but invisible in the browser until a private window.
- **Fix:** `_render` now sets `Cache-Control: no-store, no-cache, must-revalidate, max-age=0` (+ `Pragma`/`Expires`) on every rendered page/fragment, so the iframe always re-fetches fresh HTML. New profiles now show on a plain refresh.
- Reconciled the version strings: `__init__.py __version__` 0.5.3 → 0.6.1 and `config.yaml` 0.6.0 → 0.6.1 (they had drifted apart).

## 0.6.0.post1 — 2026-05-25 (same-day Playwright fix)

Patch the Playwright mock infrastructure that shipped broken in v0.6.0.
No panel behavior change (only test infrastructure + cosmetic version string).

### Fixed

- **Playwright suite was 7/21 passing → now 21/21.** Root cause: globalSetup runs in a separate Node process from the test workers, so `mock-state.ts` module-level `_state` was a different object in each — tests called `setMode()` in their worker but HTTP requests hit the globalSetup-hosted server's separate state copy. Fix: moved `startMockApiServer` into `test.beforeAll` inside suite.spec.ts so the server runs in the worker process (shared state).
- **`panel/app/__init__.py __version__` bumped 0.5.3 → 0.6.0.** Was missed in the v0.6.0 commit (only config.yaml updated); panel header was still showing v0.5.3 in the UI.

### Test count

7/21 → **21/21 passing in 4.7s**. The reported bug reproduction test (TC01) now correctly validates the cross-wiring fix end-to-end.

## 0.6.0 — 2026-05-25

Companion release to integration **v0.15.0** (business-logic redesign). Requires integration v0.15.0+ for the new mode-pill + effective-state banner + datetime picker; older integrations fall back to v0.5.x behavior via graceful field-presence checks.

### Added

- **Mode pill** in the dashboard state header — color-coded dropdown for the 3 modes (Active / Monitor only / Paused). On change POSTs through PATCH /limits {mode: ...}; integration emits a `mode_changed` audit row with actor=panel.
- **Effective-state-aware banner** — reads `status.effective_state` (new in integration v0.15.0). Renders the right banner for `paused` (gray) / `adult_mode` (blue) / `monitor_only` (yellow) / `enforcing_failed` (dark red with link to activity page). Falls back to the v0.5.2 monitor banner for pre-v0.15.0 integrations.
- **Datetime picker for adult-mode-until** (per PO D5). Two-tab form: "For" (existing duration dropdown) + "Until" (HTML5 datetime-local picker). Client-side JS converts via `new Date(localStr).toISOString()` to UTC ISO with Z before POST, matching the integration's §3.2.1 validator contract.
- **Actor chip column** in the Recent Activity feed. Small icon at the end of each row showing the surface (🔘 switch, 🎚️ select, 🌐 rest, 🖥️ panel, 📱 companion, 🤖 automation, 🗣️ voice_assist). Hidden for null/system rows.
- **New action icons + labels** in the audit feed: `🎚️ Mode changed`, `📺 TV target changed`.
- **`X-AppleTV-Mgmt-Source: panel` header** on every request so the integration's `_resolve_actor` (spec §3.6) tags audit rows as `actor=panel`.
- **`api_client.set_mode(profile_id, mode)`** helper. Plus `enable_adult_mode(..., until=...)` parameter.

### Wording

- `enforcing_failed` banner uses consumer-tech-natural wording per PO D9:
  - DE: "Sperre fehlgeschlagen — Apple TV läuft möglicherweise weiter. Siehe Protokoll →"
  - (EN equivalent: "Couldn't block — TV may still be playing. See audit log.")
  Rather than the legalistic "Durchsetzung fehlgeschlagen / Enforcement failed".

### Playwright test suite (new)

`tests/playwright/` scaffold (committed earlier in `9397365`):
- 21 test cases covering all 15 spec §6 scenarios + 6 extras.
- **TC01 is the reported bug reproduction:** toggle legacy enforcement switch, assert adult_mode entity state UNCHANGED + select.mode reflects toggle + effective-state banner correct.
- Mock infrastructure for AdGuard (in-memory + can return 500 for enforcing_failed) + Apple TV media_player + Sonos/TTS + HA WS API.
- `--hw-in-loop` mode for the Pi on the LAN (read-paths only, every test wraps in try/finally to restore profile to known-good).
- CI workflow extended with Node 22 + chromium install.

## 0.5.3 — 2026-05-24

Requires integration v0.14.2+.

### Added

- Render mappings in the Recent Activity feed for two action types
  added in integration v0.14.2 and earlier:
  - `🚨 Turn-off FAILED` (kind-warn-strong, red border) — surfaces
    silent pyatv companion-protocol failures so the parent sees them.
  - `🔊 Announcement` (kind-info) — explicit icon + label for the
    voice_announcement action type (was falling back to the default
    `•` bullet).

## 0.5.2 — 2026-05-24

Two Dashboard additions. Requires integration v0.14.0+.

### Added

- **Monitor-mode banner** on the state card. When
  `status.enforcement_enabled` is `false`, a blue banner reads
  "Monitor mode — tracking usage but *not* blocking the Apple TV."
  Reflects the integration's new `enforcement_enabled` field; toggle
  it via the new `switch.<profile>_enforcement_enabled` entity.
- **Quick extension grants** beside the adult-mode form:
  **+15 / +30 / +60 / −15** buttons. Each POSTs to a new
  `/admin/actions/extension/{profile_id}` panel route which calls the
  integration's `POST /extension` endpoint. Same CSRF + error UX
  wrapper as the other Dashboard actions; result lands as an
  `Extension` row in the audit feed within ~1s.

### CSS

- `.monitor-banner`, `.quick-grant`, `.btn-sm` classes added.

## 0.5.1 — 2026-05-24

Two visibility additions. Requires integration v0.12.2+.

### Added

- **Current-session line on the Dashboard state badge.** Whenever the
  Apple TV is playing, the state card now reads
  `Playing: Netflix [movies] · since 10:13 · 12m this session`.
  Source of truth: integration's new `current_session_started_at` +
  `current_session_duration_min` fields in `/status`.
- **`▶️ App opened` / `⏹️ App closed` rows in the Recent Activity feed.**
  Driven by the integration's new `app_started` / `app_ended` action
  types (v0.12.2+). Distinctive blue accent for opened, muted for
  closed.

### Why

User asked why Netflix activity that "started at 10:00" wasn't
showing. Integration was counting from 10:13 (when playback actually
began — Netflix navigation is invisible to pyatv). The session-start
line makes that timing obvious instead of hidden behind a single
"used today" number.

## 0.5.0 — 2026-05-23

Dashboard now surfaces what the integration actually did. Requires
integration v0.12.0+.

### Why

Reviewing yesterday's data (2026-05-22) we found a morning enforcement
event at 09:15 that nobody knew had happened — the state machine returns
to OK after enforcement so the Dashboard showed no trace. New audit log
+ Recent activity card fix that.

### Added

- **"Recent system activity" card on the Dashboard** — last 10 entries,
  newest first, auto-refresh every 15s. Each entry has an icon, a
  human label (`Enforced` / `Released` / `Bypass attempts` / `Warning` /
  `Request decided` / `Adult mode on` / `Extension` / `Limits updated`),
  a relative timestamp (`5 min ago` / `today 09:15` / `Tue 14:32`), and
  optional bundle id of the app in play at the time.
- **Coalesced bypass entries** render with a distinctive red border +
  count badge (`Bypass attempts × 30`) so a 30-min standoff shows as
  ONE entry, not 30.
- `time_ago` Jinja filter for relative time rendering.
- API client gained `actions(profile_id, limit, date_from, date_to)`.

### Changed

- The Dashboard card order is now: state → groups → pending requests →
  recent activity.



Two visible fixes.

### Fixed

- **Sidebar icon now renders.** `panel_icon: "mdi:apple-tv"` was
  deprecated in MDI several years ago and isn't in HA's current bundled
  icon set, so the sidebar entry showed as the default fallback. Changed
  to `mdi:television-play` (always present). Override via
  `panel/config.yaml` if you want a different glyph.
- **Analytics chart bars are visible again.** The `.day-col` was
  missing `height: 100%`, so the `flex: 1` on `.day-bar-wrap` collapsed
  to its `min-height: 4px` (basically invisible). Restructured the
  column as a 3-row grid (bar / label / value); rotated labels
  removed in favor of a `short_day` filter (`Mon`/`Tue` for current
  week, `12 May` for older dates); empty days now show a faint stub
  + an em-dash for the value. Today's column has its label coloured.
  Auto-thins x-axis labels on 30/90-day ranges.

## 0.4.0 — 2026-05-18

Limits editing — full per-weekday grid with inline save. Requires
integration v0.11.0+.

### Added

- **Limits page redesigned**: 7-column weekly grid for daily budget +
  per-group budgets. Each cell either inherits the Base column (placeholder
  shown) or carries an override (highlighted in blue). Today's column
  has an outline highlight + "Today: mon / budget 60m" badge in the header.
- **Quiet-windows grid**: separate row per weekday + a Base row.
  Per-day quiet windows replace the base for that day.
- **Inline save**: form POSTs to `/admin/limits/{id}` → backend calls
  the integration's `PATCH /limits` → renders the updated section in
  place (htmx outerHTML swap on the `<section>`).
- "Saved ✓" flash banner after a successful save.
- Validation errors from the integration surface as a red banner with
  the upstream message.

### Changed

- API client gained `patch_limits()` (uses POST internally because the
  HA Supervisor proxy doesn't forward PATCH — alias provided by the
  integration v0.11.0 endpoint).
- "Edit in HA options flow" link still present as a secondary action
  for things the form doesn't yet cover (e.g., adding new groups).

### Mobile

- Weekly grid collapses to 2-column layout on narrow screens (label +
  per-day rows). Inputs sized for touch.

### Polish

- `bundle_id == "unknown"` (Apple TV on but pyatv can't read app id —
  common for games) now renders as **"Apple TV (app not identified)"**
  instead of the literal string `unknown` in Top Apps + the Activity
  log. Time still counts against the daily budget. Back-tagging from
  the Activity page is planned for a follow-up.

## 0.3.0 — 2026-05-17

QA review hardening pass. Requires integration v0.10.0+.

- Action endpoints (`/admin/actions/*`) now return a visible error
  banner + HTTP 503 when the upstream call fails, instead of silently
  re-rendering unchanged state. Retry button included in the banner.
- CSRF guard: actions now reject POSTs not arriving from HA's ingress
  proxy (172.30.32.2 / 127.0.0.1) and POSTs whose `Origin`/`Referer`
  doesn't match the request host.
- Startup health probe: addon now calls the integration's `/health`
  endpoint on boot and logs a loud ERROR if `auth_required=true` but
  no `api_key` is configured on the addon (was silently 401-ing every
  fragment).
- Mobile-responsive layout (`@media (max-width: 600px)`): sidebar
  collapses to a horizontal scroll strip; cards stack; mini-bars hide
  on activity table.
- A11y pass: `aria-hidden` on decorative SVGs, `aria-live="polite"`
  on auto-refresh cards, `aria-label="Primary navigation"` on the nav,
  visible `:focus-visible` outlines, skip-to-content link.

## 0.2.0 — 2026-05-17

Major UI expansion. Requires integration v0.9.0+.

- New: addon icon (`icon.svg`)
- New: sidebar with 4 entries — Dashboard, Activity, Analytics, Limits
- New: **Limits** page — read-only view of every limit (daily + per-group budgets, quiet windows, adult-mode duration, TV-shutdown config) with a one-click button that deep-links to the integration's options flow
- New: **Activity** page — chronological event log with date picker, total minutes per day, mini-bar per session
- New: **Analytics** page — 4 stat cards (total, daily average, active days, daily budget), 7/30/90-day daily-totals chart with budget line overlay, top-10 apps in range
- Polish: per-group bars on the dashboard now show "X min left" inline

## 0.1.0 — 2026-05-17

Initial release.

- Sidebar panel ("Apple TV Mgmt") behind HA ingress, admin-only
- Dashboard page: state badge, per-group bars, pending requests inline, adult-mode toggle
- htmx auto-refresh every 5s (configurable)
- Talks to `appletv_mgmt` integration via `http://supervisor/core/api/appletv_mgmt/*`
