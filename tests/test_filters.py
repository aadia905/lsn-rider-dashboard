"""Riders, Expiring and Fleet filters combine, stay in the operator's markets, and ignore hand-typed nonsense."""

from datetime import timedelta

from app.models import Asset, Document, DocumentType, db, today

from .conftest import login, make_rider, make_user

NAMES = ("Ann Visa", "Bob Late", "Cy Pool", "Ksa Rider")


def doc(rider, doc_type, days, number=None):
    db.session.add(Document(rider=rider, document_type=doc_type, document_number=number or f"TEST-{rider.full_name}-{days}",
                            issue_date=today() - timedelta(days=400), expiry_date=today() + timedelta(days=days)))
    db.session.commit()


def setup(client):
    visa, licence = (DocumentType(market="UAE", name=n) for n in ("Visa", "Driving licence"))
    ksa_visa = DocumentType(market="KSA", name="Visa")
    db.session.add_all([visa, licence, ksa_visa])
    ann, bob, cy = make_rider("Ann Visa"), make_rider("Bob Late"), make_rider("Cy Pool")
    ksa = make_rider("Ksa Rider", market="KSA")
    ann.status, ann.manpower_partner, ann.nationality = "active", "Partner A (fake)", "Nepal"
    bob.status, bob.manpower_partner, bob.nationality = "active", "Partner B (fake)", "India"
    ksa.manpower_partner = "Partner A (fake)"
    doc(ann, visa, 200, number="784-1111-2222222-1"), doc(ann, licence, 10)
    doc(bob, visa, -3)
    doc(cy, licence, 100)
    doc(ksa, ksa_visa, -1)
    db.session.add(Asset(market="UAE", type="bike", identifier="B12345", rider=bob))
    db.session.add(Asset(market="UAE", type="cycle", identifier="CYCLE-1"))
    db.session.commit()
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")


def names(client, path="/operator/", **args):
    html = client.get(path, query_string=args).get_data(as_text=True)
    return {n for n in NAMES if f">{n}<" in html}


def test_board_filters_combine(client):
    setup(client)
    assert names(client) == {"Ann Visa", "Bob Late", "Cy Pool"}
    assert names(client, status="active") == {"Ann Visa", "Bob Late"}
    assert names(client, status="onboarding") == {"Cy Pool"}
    assert names(client, partner="Partner A (fake)") == {"Ann Visa"}  # never the KSA rider with the same partner
    assert names(client, partner="none") == {"Cy Pool"}
    assert names(client, nationality="India") == {"Bob Late"}
    assert names(client, vehicle="yes") == {"Bob Late"}
    assert names(client, vehicle="no") == {"Ann Visa", "Cy Pool"}
    assert names(client, doc="Visa") == {"Ann Visa", "Bob Late"}  # who has one
    assert names(client, doc="Visa", show="missing") == {"Cy Pool"}
    assert names(client, doc="Driving licence", show="30") == {"Ann Visa"}
    assert names(client, doc="Visa", show="30") == set()  # Ann's 30-day document is her licence, not her visa
    assert names(client, status="active", show="expired") == {"Bob Late"}


def test_search_finds_partner_plate_and_exact_document_number(client):
    setup(client)
    assert names(client, q="partner b") == {"Bob Late"}
    assert names(client, q="b123") == {"Bob Late"}
    assert names(client, q="784 1111 2222222 1") == {"Ann Visa"}  # spaces and dashes don't matter
    assert names(client, q="784-1111") == set()  # numbers match whole, never in part


def test_unknown_filter_values_are_ignored_and_never_widen(client):
    setup(client)
    everyone = names(client)
    for args in ({"status": "boss"}, {"partner": "Nobody"}, {"doc": "Passport"}, {"vehicle": "maybe"}, {"sort": "salary"},
                 {"market": "KSA"}, {"nationality": "Atlantis"}):
        assert names(client, **args) == everyone, args


def test_sorting_and_active_filter_tags(client):
    setup(client)
    html = client.get("/operator/?sort=name").get_data(as_text=True)
    assert html.index(">Ann Visa<") < html.index(">Bob Late<") < html.index(">Cy Pool<")
    html = client.get("/operator/").get_data(as_text=True)
    assert html.index(">Bob Late<") < html.index(">Ann Visa<")  # expired first by default
    html = client.get("/operator/?status=active&partner=Partner+A+%28fake%29").get_data(as_text=True)
    assert "Remove filter Status: Active" in html and "Remove filter Partner: Partner A (fake)" in html
    assert 'href="/operator/?partner=Partner+A+(fake)"' in html  # dropping Status keeps Partner


def test_csv_export_follows_every_filter(client):
    setup(client)
    text = client.get("/operator/riders.csv?status=active&vehicle=yes").get_data(as_text=True)
    assert "Bob Late" in text and "Ann Visa" not in text and "Cy Pool" not in text


def test_expiring_filters(client):
    setup(client)
    assert names(client, "/operator/expiring") == {"Ann Visa", "Bob Late"}
    assert names(client, "/operator/expiring", doc="Visa") == {"Bob Late"}
    assert names(client, "/operator/expiring", q="ann") == {"Ann Visa"}
    assert names(client, "/operator/expiring", partner="Partner B (fake)", window="expired") == {"Bob Late"}


def test_fleet_filters(client):
    setup(client)

    def plates(**args):
        html = client.get("/operator/fleet", query_string=args).get_data(as_text=True)
        return {p for p in ("B12345", "CYCLE-1") if f">{p}<" in html}

    assert plates() == {"B12345", "CYCLE-1"}
    assert plates(type="cycle") == {"CYCLE-1"}
    assert plates(assigned="pool") == {"CYCLE-1"}
    assert plates(q="bob") == {"B12345"}
    assert plates(service="unknown") == {"B12345", "CYCLE-1"}
    assert plates(service="overdue") == set()
