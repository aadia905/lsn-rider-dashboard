"""Attrition and aging reports: leavers by month with days served, open cases and money owed by age; own markets only."""

from datetime import timedelta
from decimal import Decimal as D

from app import compliance, reports
from app.models import LiabilityItem, db, today

from .conftest import login, make_rider, make_user


def test_attrition_and_aging(client):
    day = today()
    left = make_rider("Gone Rider")
    left.status, left.deployment_date, left.exit_date = "exited", day - timedelta(days=100), day - timedelta(days=1)
    ran = make_rider("Ran Rider")
    ran.status, ran.deployment_date, ran.exit_date = "absconded", day - timedelta(days=60), day - timedelta(days=2)
    make_rider("Still Here").status = "active"
    elsewhere = make_rider("KSA Leaver", market="KSA")
    elsewhere.status, elsewhere.exit_date = "exited", day
    db.session.add(LiabilityItem(market="UAE", rider_id=left.id, head_code="loan", description="Loan", original_amount=D("900"),
                                 outstanding=D("600"), start_date=day - timedelta(days=40)))
    compliance.open_case("UAE", "acc", "Minor accident", rider=ran, due=day - timedelta(days=1))
    db.session.commit()

    months, working, served = reports.attrition(["UAE"], day)
    this = months[0] if months[0].first == (day - timedelta(days=1)).replace(day=1) else months[1]
    assert sum(m.left for m in months) == 2 and sum(m.absconded for m in months) == 1 and working == 1
    assert sorted(served) == [58, 99] and this.left >= 1
    assert reports.money_aging(["UAE"], day)[2] == (1, D("600"))  # 40 days: the 31–90 bucket
    cases, overdue = reports.case_aging(["UAE"], day)
    assert cases == {"acc": [1, 0, 0, 0]} and overdue == 1

    make_user("op@example.com")
    login(client, "op@example.com")
    page = client.get("/operator/reports").get_data(as_text=True)
    assert "Attrition" in page and "600.00" in page and "Accident" in page and "KSA Leaver" not in page
