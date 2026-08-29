# Apple TV Mgmt — Admin Panel

A Home Assistant add-on that adds an **Apple TV Mgmt** entry to the sidebar — a parent-facing admin UI for the [ha-appletv-mgmt](https://github.com/jarvis2k1/ha-appletv-mgmt) integration. See how much screen time the kids have used, grant "5 more minutes", approve their requests, tune the daily limits, and drive the TV — all without touching YAML or the HA developer tools.

Built with FastAPI + Jinja2 + htmx, served behind HA ingress. No JavaScript framework, no build step, no exposed network port.

![The panel dashboard — status, budget, per-category usage, TV remote, and pending requests](docs/images/dashboard.png)

---

## The four tabs

### Dashboard — everything at a glance

The daily driver. The hero card shows the current state (**OK / WARNING / GRACE / ENFORCING**), what's playing right now, and the daily budget bar. From here a parent can add minutes (+15 / +30 / +60 / −15), flip on **adult mode** for a movie night, see **today by category**, drive the **TV remote** (volume, channel, source, power), and approve or deny any **pending "more time" requests** — all in one screen. It live-updates every few seconds via htmx polling.

### Activity — what happened today

![Activity — a chronological log of every app session](docs/images/activity.png)

A chronological log of every app session attributed to the Apple TV, with start/end times and durations. Pick any past date to see that day's history. The currently-playing session shows as **LIVE**.

### Analytics — patterns over time

![Analytics — daily totals vs. budget with top apps](docs/images/analytics.png)

Daily / weekly / monthly viewing trends over a 7-, 30-, or 90-day window: total and daily-average time, active days, days over budget, a daily-totals-vs-budget bar chart, and the top apps in the range. All computed from the integration's append-only event log.

### Limits — a spreadsheet for the rules

![Limits — per-weekday budgets, group budgets, and quiet windows](docs/images/limits.png)

Every rule as a weekday grid. The **Base** column is the default; set a per-day cell to override just that weekday (e.g. 120 min on Sat/Sun, 60 on schooldays) and leave it blank to inherit the base. Covers the **daily budget**, **per-group budgets** (movies / tv_shows / gaming / other), and **quiet windows** (bedtime / school hours). Today's column is highlighted. Save writes straight back through the integration's REST API.

---

## Prerequisites

- **Home Assistant OS** or **Supervised** (add-ons require the Supervisor).
- The [ha-appletv-mgmt](https://github.com/jarvis2k1/ha-appletv-mgmt) integration installed, with at least one profile (config entry) created. Requires integration **v0.7.0 or newer** (the REST API this panel talks to landed in 0.7.0).

## Install

This is a standalone add-on, distributed from this repository. HA doesn't know about it until you add the repo to your add-on store:

1. In Home Assistant go to **Settings → Add-ons → Add-on Store**.
2. Click the **⋮** menu (top-right) → **Repositories**.
3. Paste `https://github.com/jarvis2k1/ha-appletv-mgmt-panel` and click **Add**, then close the dialog.
4. The **Apple TV Mgmt Panel** add-on now appears in the store (scroll down / refresh). Open it and click **Install**.
5. Once installed, click **Start**. Leave *Start on boot* and *Watchdog* on if you want it always available.

A new **Apple TV Mgmt** entry appears in the left sidebar (visible to admin users). Open it — that's the dashboard above.

> **One-click add:** [![Open your Home Assistant instance and add this add-on repository.](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fjarvis2k1%2Fha-appletv-mgmt-panel)

## Configuration

Set these on the add-on's **Configuration** tab.

| Option | Default | Description |
|---|---|---|
| `api_key` | `""` | Bearer token for the integration's REST API. Leave empty if the integration runs in open mode (no `api_key` set in its options flow). If you set an `api_key` on the integration, put the **same** value here. |
| `refresh_seconds` | `5` | How often the dashboard fragments poll for updates. Lower = snappier UI but more load on HA. |

## How it talks to the integration

The add-on runs on the Supervisor network and calls the integration's REST API through HA Core:

```
HA Web UI (sidebar)
   └──> HA Ingress
         └──> Panel add-on  :8099  (FastAPI + htmx)
                └──> http://supervisor/core/api/appletv_mgmt/*   (REST API)
                      └──> ha-appletv-mgmt integration  (HA Core)
```

It authenticates to HA Core with the add-on's own `SUPERVISOR_TOKEN`. If you've additionally set an `api_key` on the integration, mirror it in the `api_key` option above so the panel can pass it through. Nothing is exposed on the LAN — the panel is reachable only through HA's authenticated ingress.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the full module layout.

## Screenshots

The images above are captured from the local preview harness (mock data — no real usage). Live, they show your own profiles.

## License

[MIT](LICENSE) — see LICENSE.
