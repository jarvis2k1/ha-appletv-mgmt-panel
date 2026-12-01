"""v0.14.0 — the "One budget for everything" checkbox round-trips to PATCH."""
from __future__ import annotations

from starlette.datastructures import FormData

from app.routes import _form_to_limits_patch


def _patch(*pairs):
    return _form_to_limits_patch(FormData(list(pairs)))


def test_ticked_box_sends_true():
    # The hidden "0" comes first; the ticked checkbox's "1" must win.
    assert _patch(("single_budget", "0"), ("single_budget", "1"))["single_budget"] is True


def test_unticked_box_sends_false():
    assert _patch(("single_budget", "0"))["single_budget"] is False


def test_caps_are_still_submitted_alongside():
    out = _patch(("single_budget", "0"), ("single_budget", "1"),
                 ("group_budgets[movies]", "30"))
    assert out == {"single_budget": True, "group_budgets": {"movies": 30}}


def _render(limits: dict) -> str:
    from app.routes import _env
    tmpl = _env.get_template("fragments/limits_section.html")
    base = {
        "display_name": "Living Room", "apple_tv_entity_id": "media_player.x",
        "profile_id": "p1", "today": {"weekday": "sun", "daily_budget_min": 30},
        "daily_budget_min": 30, "weekdays": ["mon", "sun"],
        "weekday_budgets_min": {}, "group_budgets_min": {"movies": 30},
        "weekday_group_budgets_min": {}, "quiet_windows": "",
        "weekday_quiet_windows": {},
    }
    base.update(limits)
    return tmpl.render(p=base, base="", saved=False)


def test_checkbox_hidden_for_integrations_older_than_0_25():
    """Pre-0.25 integrations reject unknown PATCH keys; the hidden
    single_budget=0 input would make every Save fail."""
    html = _render({})
    assert 'name="single_budget"' not in html


def test_checkbox_shown_and_ticked_when_integration_reports_it():
    html = _render({"single_budget": True})
    assert 'name="single_budget"' in html
    assert "checked" in html.split('name="single_budget" value="1"')[1][:80]
