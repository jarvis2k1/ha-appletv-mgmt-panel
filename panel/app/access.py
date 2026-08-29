"""v0.10.0 — per-user access control for the ingress panel.

WHY THIS EXISTS
---------------
Until v0.10.0 the addon shipped `panel_admin: true`, so Home Assistant only
showed the panel to *admin* users and the panel itself trusted whoever
reached it. That is too coarse for a household: the panel is the thing that
controls a child's screen time, so the people who may open it are not the
same set as "people who may reconfigure the smart home".

HA's ingress gate is binary — admins-only, or every logged-in user. Neither
is right. So the addon now declares `panel_admin: false` (any HA user may
*reach* it) and enforces its own explicit allow-list here.

Home Assistant's ingress proxy injects the authenticated user's identity as
request headers; `X-Remote-User-Id` is the stable HA user id (the same id
that appears in `.storage/auth`). Nothing but HA can set these headers,
because the addon publishes no host port — ingress is the only way in.

FAIL-CLOSED
-----------
An empty allow-list denies EVERYONE, rather than falling open to "any HA
user". An unconfigured deploy that silently admitted the whole household
would reintroduce exactly the hole this module closes. The denial page shows
the caller their own user id so an admin can copy it straight into the
addon options — self-service setup without a lockout.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

# Injected by HA's ingress proxy. `-Id` is the stable user id; the other two
# are display-only and never used for authorization.
HEADER_USER_ID = "X-Remote-User-Id"
HEADER_USER_NAME = "X-Remote-User-Name"
HEADER_USER_DISPLAY = "X-Remote-User-Display-Name"


def normalize_allowlist(raw: Iterable[str] | None) -> tuple[str, ...]:
    """Clean addon-option input into comparable ids.

    Tolerates the ways a human actually fills in a YAML list: stray
    whitespace, blank rows left behind in the Supervisor UI, and mixed case
    (HA ids are hex, so case-insensitive matching is safe and forgiving of
    copy/paste).
    """
    if not raw:
        return ()
    out: list[str] = []
    for entry in raw:
        if entry is None:
            continue
        cleaned = str(entry).strip().casefold()
        if cleaned and cleaned not in out:
            out.append(cleaned)
    return tuple(out)


def is_allowed(user_id: str | None, allowed: Sequence[str]) -> bool:
    """Is this ingress caller permitted to use the panel?

    Both empty-allowlist and missing-header cases deny — see FAIL-CLOSED.
    A missing header means the request did not come through HA ingress,
    which should be impossible for this addon and is therefore suspicious.
    """
    if not allowed:
        return False
    if not user_id:
        return False
    return str(user_id).strip().casefold() in set(allowed)


def denial_page(user_id: str | None, display_name: str | None) -> str:
    """Self-contained 403 body.

    Deliberately inline — a denied caller never reaches /static, so the page
    must carry its own styling. Shows the caller their own id because the
    only way onto the allow-list is for an admin to paste it into the addon
    options, and hunting for it in `.storage/auth` is miserable. Revealing
    it to the caller costs nothing: editing addon options requires HA admin,
    which a denied non-admin user does not have.
    """
    who = (display_name or "").strip() or "You"
    uid = (user_id or "").strip()
    uid_block = (
        f'<code class="uid">{uid}</code>'
        if uid
        else '<p class="warn">No ingress identity was supplied — this request '
             "did not come through Home Assistant.</p>"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Access denied</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin:0; min-height:100vh; display:grid; place-items:center;
         font:16px/1.55 system-ui,-apple-system,"Segoe UI",sans-serif;
         background:#f4f5f7; color:#1c1f23; padding:24px; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background:#15181c; color:#e7e9ec; }}
    .card {{ background:#1e2227 !important; border-color:#2c3238 !important; }}
    .uid {{ background:#12151a !important; border-color:#2c3238 !important; }}
  }}
  .card {{ max-width:33rem; background:#fff; border:1px solid #e2e5e9;
          border-radius:14px; padding:28px 30px;
          box-shadow:0 1px 3px rgba(0,0,0,.06); }}
  h1 {{ margin:0 0 6px; font-size:1.3rem; letter-spacing:-.01em; }}
  p  {{ margin:.6rem 0; }}
  .muted {{ opacity:.72; font-size:.92rem; }}
  .warn {{ color:#b3261e; font-weight:600; }}
  .uid {{ display:block; margin:.5rem 0 0; padding:.6rem .7rem;
         background:#f4f5f7; border:1px solid #e2e5e9; border-radius:8px;
         font:13px/1.4 ui-monospace,SFMono-Regular,Menlo,monospace;
         word-break:break-all; user-select:all; }}
  ol {{ margin:.5rem 0 0; padding-left:1.25rem; }}
  li {{ margin:.3rem 0; }}
</style></head>
<body><main class="card">
  <h1>Access denied</h1>
  <p>{who} are signed in to Home Assistant, but this panel is limited to
     specific people.</p>
  <p class="muted">To grant access, a Home Assistant administrator adds the
     id below to the add-on's <strong>Allowed user IDs</strong> option:</p>
  {uid_block}
  <ol class="muted">
    <li>Settings → Add-ons → Apple TV Mgmt Panel → Configuration</li>
    <li>Add the id to <code>allowed_user_ids</code>, then Save</li>
    <li>Restart the add-on</li>
  </ol>
</main></body></html>"""
