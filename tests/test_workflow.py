"""Board search and filters, CSV export, and adding a document from a missing link."""

import io
from datetime import timedelta

import sqlalchemy as sa

from app.files import fake_pdf
from app.models import Document, DocumentType, db, today

from .conftest import login, make_rider, make_user

PDF = fake_pdf("TEST FILE")


def types(*names):
    made = [DocumentType(market="UAE", name=n) for n in names]
    db.session.add_all(made)
    db.session.commit()
    return made


def doc(rider, doc_type, days, **extra):
    d = Document(rider=rider, document_type=doc_type, document_number=f"TEST-{rider.full_name[:3]}-{days}",
                 issue_date=today() - timedelta(days=400), expiry_date=today() + timedelta(days=days), **extra)
    db.session.add(d)
    db.session.commit()
    return d


def test_board_filters_and_search(client):
    visa, medical = types("Visa", "Medical test")
    late, fine, gap = make_rider("Late Rider"), make_rider("Fine Rider"), make_rider("Gap 100% Rider")
    make_rider("Ksa Rider", market="KSA")
    doc(late, visa, -5), doc(late, medical, 200)
    doc(fine, visa, 200), doc(fine, medical, 20)
    doc(gap, visa, 300)  # no medical test
    make_user("op@example.com")
    login(client, "op@example.com")

    def names(**args):
        html = client.get("/operator/riders", query_string=args).get_data(as_text=True)
        return {n for n in ("Late Rider", "Fine Rider", "Gap 100% Rider", "Ksa Rider") if f">{n}<" in html}

    assert names() == {"Late Rider", "Fine Rider", "Gap 100% Rider"}
    assert names(show="expired") == {"Late Rider"}
    assert names(show="30") == {"Fine Rider"}
    assert names(show="missing") == {"Gap 100% Rider"}
    assert names(show="nologin") == names()  # the old filter is gone: unknown filters show everyone
    assert names(q="fine") == {"Fine Rider"}
    assert names(q="100%") == {"Gap 100% Rider"}  # % is literal, not a wildcard
    assert names(q="%") == {"Gap 100% Rider"}
    assert names(show="nonsense") == names()
    assert "Missing: Medical test" in client.get("/operator/riders").get_data(as_text=True)


def test_csv_export_is_filtered_scoped_and_formula_safe(client):
    (visa,) = types("Visa")
    evil, ok = make_rider("=HYPERLINK(1)"), make_rider("Okay Rider")
    evil.phone = "+971 50 000 9999"
    doc(evil, visa, -1, ), doc(ok, visa, 300)
    make_rider("Ksa Rider", market="KSA")
    make_user("op@example.com")
    login(client, "op@example.com")

    response = client.get("/operator/riders.csv")
    text = response.get_data(as_text=True)
    assert response.mimetype == "text/csv" and "attachment" in response.headers["Content-Disposition"]
    assert "'=HYPERLINK(1)" in text and "\n=HYPERLINK" not in text
    assert "Ksa Rider" not in text and "9999" not in text and "TEST-" not in text
    assert "Okay Rider" not in client.get("/operator/riders.csv?show=expired").get_data(as_text=True)


def test_a_missing_link_preselects_the_type_and_the_upload_saves(client):
    (medical,) = types("Medical test")
    rider = make_rider()
    make_user("op@example.com")
    login(client, "op@example.com")
    assert f'selected value="{medical.id}"' in client.get(f"/operator/riders/{rider.id}/upload?type={medical.id}").get_data(as_text=True)
    client.post(f"/operator/riders/{rider.id}/upload", content_type="multipart/form-data", data={
        "document_type": str(medical.id), "document_number": "TEST-OP", "issue_date": "2026-12-01",
        "expiry_date": "2027-12-01", "file": (io.BytesIO(PDF), "scan.pdf")})
    assert db.session.scalar(sa.select(Document)).document_number == "TEST-OP"
