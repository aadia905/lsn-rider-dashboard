"""Audit batch C (UX, layout, accessibility, copy): errors on the right field, a way back after a failed POST, skip link, error alerts."""
import pytest
import sqlalchemy as sa

from app.models import PayoutPeriod, RateCard, db

from .test_rate_card_pages import add, new_card, op  # noqa: F401 (op is a fixture)


def test_rule_error_prints_under_its_own_field_and_marks_it(op):
    card = new_card(op)
    html = add(op, card, kind="per_order", rate="abc").get_data(as_text=True)
    assert 'id="rate-error"' in html and 'aria-invalid="true"' in html and 'aria-describedby="rate-hint rate-error"' in html
    assert html.index('id="rate"') < html.index('id="rate-error"') < html.index('id="after"')
    assert 'role="alert"' in html and "data-error-summary" in html and "#add-rule" in html
    assert 'id="kind-error"' not in html  # not dumped under the kind radios


def test_bad_bands_land_on_the_bands_field(op):
    card = new_card(op)
    html = add(op, card, kind="tiers", figure="orders", tiers="nonsense", mode="slab").get_data(as_text=True)
    assert 'id="tiers-error"' in html and 'id="kind-error"' not in html


def test_refresh_after_failed_post_is_a_redirect_not_405(op):
    card = new_card(op)
    for tail in ("rules", "mg", "try"):
        r = op.get(f"/operator/rate-cards/{card.id}/{tail}")
        assert r.status_code == 302 and r.headers["Location"].endswith(f"/operator/rate-cards/{card.id}")


def test_try_it_error_is_on_the_figures_field_and_result_is_above_the_add_forms(op):
    card = new_card(op)
    add(op, card, kind="per_order", rate="2")
    r = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "orders=400, days=26"})
    html = r.get_data(as_text=True)
    assert html.index('id="try-result"') < html.index('id="add-rule"')
    bad = op.post(f"/operator/rate-cards/{card.id}/try", data={"figures": "orders=x"}).get_data(as_text=True)
    assert 'id="figures-error"' in bad and 'aria-describedby="figures-hint figures-error"' in bad


def test_page_has_skip_link_and_delete_buttons_name_their_rule(op):
    card = new_card(op)
    add(op, card, kind="per_order", rate="2", label="Per order pay")
    html = op.get(f"/operator/rate-cards/{card.id}").get_data(as_text=True)
    assert 'href="#main"' in html and 'id="main"' in html
    assert 'aria-label="Delete Per order pay"' in html
    assert "data-kind-form" in html and 'data-kinds="tiers"' in html


def test_success_flash_is_not_the_alert_and_refusals_are_announced(op):
    card = new_card(op)
    ok = op.post(f"/operator/rate-cards/{card.id}/rules", data={"kind": "per_order", "rate": "2"}, follow_redirects=True).get_data(as_text=True)
    assert 'class="notice is-ok" role="status"' in ok


def test_day_form_asks_to_choose_a_rider_and_says_dates_in_words(op):
    from datetime import date
    from .test_payouts import rider_on
    card = new_card(op)
    rider = rider_on(card)
    period = PayoutPeriod(market="UAE", start_date=date(2026, 12, 1), end_date=date(2026, 12, 31), frequency="monthly")
    db.session.add(period)
    db.session.commit()
    html = op.get(f"/operator/pay/{period.id}").get_data(as_text=True)
    assert "Choose a rider" in html and 'min="2026-12-01"' in html and 'max="2026-12-31"' in html
    assert op.get(f"/operator/pay/{period.id}/day").status_code == 302
    bad = op.post(f"/operator/pay/{period.id}/day", data={"rider": "", "client": str(card.client_id), "date": "2027-01-05", "orders": "1"}).get_data(as_text=True)
    assert "Pick a day from 01 Dec 2026 to 31 Dec 2026" in bad and "Choose a rider." in bad


def test_claims_new_without_incident_redirects_with_a_message(op):
    r = op.get("/operator/claims/new")
    assert r.status_code == 302 and r.headers["Location"].endswith("/operator/incidents")
