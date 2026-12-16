"""Number plates follow each market's format, in forms, CSV imports and lookups."""

import sqlalchemy as sa

from app import imports, plates
from app.models import Asset, db

from .conftest import login, make_rider, make_user


def test_plate_formats():
    assert plates.join("UAE", "B", "87444") == "B87444"
    assert plates.join("UAE", "AA", "1") == "AA1"
    assert plates.join("UAE", "1", "12345") == "1-12345"  # Abu Dhabi and Sharjah use number codes
    assert plates.join("UAE", "50", "7") == "50-7"
    for code, number in [("AB", "1"), ("AAA", "1"), ("0", "1"), ("51", "1"), ("B", "123456"), ("B", "")]:
        assert plates.join("UAE", code, number) is None, (code, number)
    assert plates.join("KSA", "ABJ", "1234") == "ABJ1234"
    for code, number in [("ABC", "1"), ("AB", "1"), ("ABJD", "1"), ("ABJ", "12345")]:  # C is not on Saudi plates
        assert plates.join("KSA", code, number) is None, (code, number)
    assert plates.parse("KSA", "1234 abj") == "ABJ1234"  # digits first, as often written
    assert plates.parse("UAE", "1 12345") == plates.parse("UAE", "1-12345") == "1-12345"
    assert plates.parse("UAE", "112345") is None  # code and number can't be told apart
    assert plates.split("1-12345") == ("1", "12345") and plates.split("ABJ1234") == ("ABJ", "1234")


def test_ksa_rider_enters_a_saudi_plate(client):
    rider = make_rider("Me", market="KSA")
    make_user("me@example.com", rider=rider)
    login(client, "me@example.com")
    assert client.post("/me/vehicle", data={"type": "bike", "plate_code": "B", "plate_number": "87444"}).status_code == 200  # a UAE plate
    client.post("/me/vehicle", data={"type": "bike", "plate_code": "abj", "plate_number": "1234"})
    asset = db.session.scalar(sa.select(Asset).where(Asset.rider_id == rider.id))
    assert (asset.identifier, asset.market) == ("ABJ1234", "KSA")
    page = client.get("/me/vehicle").get_data(as_text=True)
    assert 'value="ABJ"' in page and "Three letters" in page


def test_operator_adds_an_abu_dhabi_plate(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    client.post("/operator/assets/new", data={"market": "UAE", "type": "bike", "plate_code": "5", "plate_number": "12345", "owner": "lsn"})
    assert db.session.scalar(sa.select(Asset.identifier)) == "5-12345"


def test_vehicle_import_checks_the_plate_for_the_market(app):
    loaded, problems = imports.run("vehicles", b"plate,market,type\nB 87444,UAE,bike\nABJ1234,UAE,bike\nTEST-C1,UAE,cycle\n", ["UAE"], None)
    assert loaded == 2 and len(problems) == 1 and "not a UAE plate" in problems[0]
    assert set(db.session.scalars(sa.select(Asset.identifier))) == {"B87444", "TEST-C1"}
    loaded, problems = imports.run("vehicles", b"plate,market,type\n1234 ABJ,KSA,bike\n", ["KSA"], None)
    assert (loaded, problems) == (1, []) and db.session.scalar(sa.select(Asset).where(Asset.market == "KSA")).identifier == "ABJ1234"
