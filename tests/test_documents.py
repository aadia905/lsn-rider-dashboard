"""The build pack's document model: each market's tracked set, each type's own fields, ID formats, licence class
against the rider's mode, and a Saudi licence carrying the Iqama number."""

import sqlalchemy as sa

from app import documents
from app.models import Document, DocumentType, db
from app.seed import emirates_id, iqama

from .conftest import login, make_rider, make_user


def setup(client, market="UAE", mode="biker"):
    rider = make_rider(market=market)
    rider.mode = mode
    db.session.commit()
    make_user("op@example.com", role="operator", markets=(market,))
    login(client, "op@example.com")
    client.get(f"/operator/riders/{rider.id}/upload")  # creates the market's tracked set
    types = {t.name: t for t in db.session.scalars(sa.select(DocumentType).where(DocumentType.market == market))}
    return rider, types


def post(client, rider, doc_type, **fields):
    data = {"document_type": str(doc_type.id), "expiry_date": "2027-12-01"} | fields
    return client.post(f"/operator/riders/{rider.id}/upload", data=data, content_type="multipart/form-data")


def test_emirates_id_number_format_and_its_own_fields_stored_encrypted(client):
    rider, types = setup(client)
    page = post(client, rider, types["Emirates ID"], document_number="784199012345671").get_data(as_text=True)
    assert "Write it as 784-YYYY-NNNNNNN-C." in page
    assert post(client, rider, types["Emirates ID"], document_number="784-1990-1234567-1", x_name_en="Test Rider",
                x_name_ar="اسم تجريبي", x_card_number="123456789", x_sex="Male").status_code == 302
    doc = db.session.scalar(sa.select(Document))
    assert doc.issue_date is None and doc.verified_by is not None  # issue date optional; the operator verified it
    assert doc.details == {"name_en": "Test Rider", "name_ar": "اسم تجريبي", "sex": "Male", "card_number": "123456789"}
    raw = db.session.execute(sa.text("select details from document")).scalar()
    assert "Test Rider" not in raw and "123456789" not in raw
    page = client.get(f"/operator/riders/{rider.id}").get_data(as_text=True)
    assert "Card number (changes on reissue)" in page and "اسم تجريبي" in page


def test_a_motorcyclist_needs_a_motorcycle_licence_and_a_cyclist_none(client):
    rider, types = setup(client)
    assert types["Driving licence"] in rider.missing_types()
    page = post(client, rider, types["Driving licence"], document_number="1234567", x_licence_class="Light vehicle").get_data(as_text=True)
    assert "A motorcyclist needs a motorcycle licence." in page
    post(client, rider, types["Driving licence"], document_number="1234567", x_licence_class="Motorcycle")
    assert types["Driving licence"] not in rider.missing_types()

    rider.mode = "cyclist"
    db.session.commit()
    assert [t.name for t in rider.missing_types()] == ["Emirates ID", "Insurance card", "Labour contract", "Visa"]  # the AMNET sheet


def test_a_licence_of_the_wrong_class_counts_as_missing_once_the_rider_becomes_a_motorcyclist(client):
    rider, types = setup(client, mode="cyclist")
    post(client, rider, types["Driving licence"], document_number="1234567", x_licence_class="Light vehicle")
    assert types["Driving licence"] not in rider.missing_types()
    rider.mode = "biker"
    db.session.commit()
    assert types["Driving licence"] in rider.missing_types()


def test_ksa_iqama_format_and_the_licence_carries_its_number(client):
    rider, types = setup(client, market="KSA")
    assert set(types) == {"Iqama", "Driving licence", "Insurance card", "Medical test"}
    assert "Write it as 10 digits, starting with 2." in post(client, rider, types["Iqama"], document_number="1234567890").get_data(as_text=True)
    assert post(client, rider, types["Iqama"], document_number="2123456789").status_code == 302
    page = post(client, rider, types["Driving licence"], document_number="2999999999", x_licence_class="Motorcycle").get_data(as_text=True)
    assert "carries the Iqama number" in page
    assert post(client, rider, types["Driving licence"], document_number="2123456789", x_licence_class="Motorcycle",
                x_blood_type="O+").status_code == 302


def test_religion_is_not_a_field_anywhere():
    assert all(e.key != "religion" and "religion" not in e.label.lower() for spec in documents.SPECS.values() for e in spec.extras)


def test_seeded_numbers_fit_the_format_but_fail_the_check_digit():
    import random
    from datetime import date
    from app.seed import check_digit
    rng = random.Random(1)
    for _ in range(50):
        eid, iq = emirates_id(rng, date(1990, 1, 1)), iqama(rng)
        assert documents.EMIRATES_ID_RE.match(eid) and documents.IQAMA_RE.match(iq)
        digits = eid.replace("-", "")
        assert check_digit(digits[:-1]) != int(digits[-1]) and check_digit(iq[:-1]) != int(iq[-1])
