"""The expiry view: one row per document, windows by bucket, filterable by market."""

from datetime import timedelta

from app.models import Document, DocumentType, db, today

from .conftest import login, make_rider, make_user


def add(rider, name, days):
    t = DocumentType(market=rider.market, name=f"{name} {rider.market}")
    db.session.add(Document(rider=rider, document_type=t, document_number=f"TEST-{name}",
                            issue_date=today() - timedelta(days=800), expiry_date=today() + timedelta(days=days)))
    db.session.commit()


def rows(client, **args):
    html = client.get("/operator/expiring", query_string=args).get_data(as_text=True)
    return [n for n in ("Visa UAE", "Medical UAE", "Licence UAE", "Permit UAE", "Later UAE", "Visa KSA") if f'<td class="p2">{n}<' in html]


def test_every_expiring_document_is_listed_soonest_first(client):
    rider = make_rider()
    add(rider, "Medical", 20), add(rider, "Visa", -3), add(rider, "Licence", 45), add(rider, "Permit", 80), add(rider, "Later", 200)
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert rows(client) == ["Visa UAE", "Medical UAE", "Licence UAE", "Permit UAE"]  # the same rider four times; 200 days is out
    assert rows(client, window="expired") == ["Visa UAE"]
    assert rows(client, window="30") == ["Medical UAE"]
    assert rows(client, window="60") == ["Licence UAE"]
    assert rows(client, window="90") == ["Permit UAE"]
    assert rows(client, window="junk") == rows(client)


def test_market_filter_only_narrows_within_the_operators_own_markets(client):
    add(make_rider("Uae Rider"), "Visa", 5)
    add(make_rider("Ksa Rider", market="KSA"), "Visa", 5)
    make_user("both@example.com", role="operator", markets=("UAE", "KSA"))
    make_user("uae@example.com", role="operator", markets=("UAE",))
    login(client, "both@example.com")
    assert rows(client) == ["Visa UAE", "Visa KSA"]
    assert rows(client, market="KSA") == ["Visa KSA"]
    assert "All markets" in client.get("/operator/expiring").get_data(as_text=True)
    assert "Ksa Rider" not in client.get("/operator/?market=UAE").get_data(as_text=True)
    client.post("/logout")
    login(client, "uae@example.com")
    assert rows(client, market="KSA") == ["Visa UAE"]  # not their market: ignored, never widened
    assert "All markets" not in client.get("/operator/expiring").get_data(as_text=True)
