"""Expiry and compliance live in the Riders section; the old Expiring and Compliance pages only redirect there. Pages show one market."""

from datetime import timedelta

from app.models import Document, DocumentType, db, today

from .conftest import login, make_rider, make_user


def add(rider, name, days):
    t = DocumentType(market=rider.market, name=f"{name} {rider.market}")
    db.session.add(Document(rider=rider, document_type=t, document_number=f"TEST-{name}",
                            issue_date=today() - timedelta(days=800), expiry_date=today() + timedelta(days=days)))
    db.session.commit()


def names(client):
    html = client.get("/operator/riders").get_data(as_text=True)
    return [n for n in ("Uae Rider", "Ksa Rider") if n in html]


def test_old_expiring_links_land_on_the_riders_board_with_the_same_filter(client):
    make_user("op@example.com")
    login(client, "op@example.com")
    assert client.get("/operator/expiring").headers["Location"] == "/operator/riders"
    assert client.get("/operator/expiring?window=expired").headers["Location"] == "/operator/riders?show=expired"
    assert client.get("/operator/expiring?window=30").headers["Location"] == "/operator/riders?show=30"
    assert ">Expiring<" not in client.get("/operator/").get_data(as_text=True)


def test_pages_show_the_market_picked_in_the_header_and_never_another(client):
    add(make_rider("Uae Rider"), "Visa", 5)
    add(make_rider("Ksa Rider", market="KSA"), "Visa", 5)
    make_user("both@example.com", markets=("KSA", "UAE"))
    make_user("uae@example.com", markets=("UAE",))
    login(client, "both@example.com")
    assert names(client) == ["Uae Rider"]  # the UAE first, whatever order the markets were given in
    assert 'aria-pressed="true">UAE' in client.get("/operator/riders").get_data(as_text=True)
    page = client.post("/market", data={"market": "KSA", "next": "/operator/riders/some-id?x=1"})
    assert page.headers["Location"] == "/operator/riders"  # back to the section, not a UAE record
    assert names(client) == ["Ksa Rider"]
    client.post("/logout")
    login(client, "uae@example.com")
    client.post("/market", data={"market": "KSA", "next": "/operator/riders"})
    assert names(client) == ["Uae Rider"]  # not their market: ignored, never widened
    assert "market-switch" not in client.get("/operator/riders").get_data(as_text=True)


def test_compliance_lives_in_riders_and_old_links_still_work(client):
    make_user("op@example.com")
    login(client, "op@example.com")
    assert client.get("/operator/compliance?wf=dl").headers["Location"] == "/operator/riders/cases?wf=dl"
    page = client.get("/operator/riders/cases?wf=dl").get_data(as_text=True)
    assert "Open cases · UAE" in page and "Gate policy" in page and '<a href="/operator/riders/cases" aria-current="page">' in page
    assert ">Compliance<" not in client.get("/operator/").get_data(as_text=True)
