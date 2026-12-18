"""Several operators; mega operators manage them. The original comes from the environment and can't be removed in the app."""

import re

import sqlalchemy as sa

from app.models import User, db

from .conftest import PASSWORD, login, make_rider, make_user

MEGA_PW = "mega password from env"


def make_mega(app, monkeypatch, email="mega@example.com", password=MEGA_PW):
    monkeypatch.setenv("SUPER_OPERATOR_EMAIL", email)
    monkeypatch.setenv("SUPER_OPERATOR_PASSWORD", password)
    result = app.test_cli_runner().invoke(args=["ensure-super-operator"])
    assert result.exit_code == 0, result.output
    return db.session.scalar(sa.select(User).where(User.email == email))


def test_env_creates_and_updates_the_mega_operator(app, client, monkeypatch):
    mega = make_mega(app, monkeypatch)
    assert mega.is_super and not mega.must_change_password
    assert login(client, "mega@example.com", MEGA_PW).headers["Location"] == "/operator/"

    make_mega(app, monkeypatch, password="a brand new env password")  # .env changed
    other = app.test_client()
    assert "/operator/" not in login(other, "mega@example.com", MEGA_PW).headers.get("Location", "")
    assert login(other, "mega@example.com", "a brand new env password").status_code == 302


def test_only_one_mega_operator_and_short_password_refused(app, monkeypatch):
    first = make_mega(app, monkeypatch, email="first@example.com")
    make_mega(app, monkeypatch, email="second@example.com")
    db.session.refresh(first)
    assert not first.is_super
    monkeypatch.setenv("SUPER_OPERATOR_PASSWORD", "short")
    assert app.test_cli_runner().invoke(args=["ensure-super-operator"]).exit_code != 0


def test_mega_operator_adds_an_operator_who_can_log_in(app, client, monkeypatch):
    make_mega(app, monkeypatch)
    login(client, "mega@example.com", MEGA_PW)
    page = client.post("/operator/team", data={"email": "New.Op@example.com", "markets": ["UAE"]}).get_data(as_text=True)
    temp = re.search(r"<code>([^<]+)</code>", page).group(1)
    new = db.session.scalar(sa.select(User).where(User.email == "new.op@example.com"))
    assert new.markets == ["UAE"] and not new.is_super and new.must_change_password
    assert login(app.test_client(), "new.op@example.com", temp).status_code == 302


def test_disabled_operator_is_logged_out_and_refused(app, client, monkeypatch):
    make_mega(app, monkeypatch)
    op = make_user("op@example.com")
    op_client = app.test_client()
    login(op_client, "op@example.com")
    assert op_client.get("/operator/").status_code == 200

    login(client, "mega@example.com", MEGA_PW)
    client.post(f"/operator/team/{op.id}/active", data={"active": "0"})
    assert op_client.get("/operator/").status_code == 302  # open session ended
    assert "/operator/" not in login(app.test_client(), "op@example.com").headers.get("Location", "")

    client.post(f"/operator/team/{op.id}/active", data={"active": "1"})
    assert login(app.test_client(), "op@example.com", PASSWORD).headers["Location"] == "/operator/"


def test_normal_operators_cannot_manage_the_team(app, client, monkeypatch):
    mega = make_mega(app, monkeypatch)
    other = make_user("other@example.com")
    make_user("op@example.com")
    login(client, "op@example.com")
    assert client.get("/operator/team").status_code == 403
    assert client.post("/operator/team", data={"email": "x@example.com", "markets": ["UAE"]}).status_code == 403
    assert client.post(f"/operator/team/{other.id}/active", data={"active": "0"}).status_code == 403
    assert client.post(f"/operator/team/{other.id}/reset-password").status_code == 403
    assert "Team" not in client.get("/operator/").get_data(as_text=True)
    db.session.refresh(other)
    assert other.active and db.session.get(User, mega.id).is_super


def test_mega_operator_cannot_be_changed_from_the_ui(app, client, monkeypatch):
    mega = make_mega(app, monkeypatch)
    login(client, "mega@example.com", MEGA_PW)
    assert client.post(f"/operator/team/{mega.id}/active", data={"active": "0"}).status_code == 404
    assert client.post(f"/operator/team/{mega.id}/reset-password").status_code == 404
    db.session.refresh(mega)
    assert mega.active


def test_seed_reset_keeps_the_mega_operator(app, client, monkeypatch):
    make_mega(app, monkeypatch)
    result = app.test_cli_runner().invoke(args=["seed", "--reset"])
    assert result.exit_code == 0, result.output
    assert "Mega operator ready." in result.output
    assert login(client, "mega@example.com", MEGA_PW).headers["Location"] == "/operator/"


def test_only_the_mega_operator_reads_the_audit_log_with_links_and_filters(app, client, monkeypatch):
    mega = make_mega(app, monkeypatch)
    rider = make_rider()
    op = make_user("op@example.com")
    other = app.test_client()
    login(other, "op@example.com")
    other.get(f"/operator/riders/{rider.id}")  # logs rider_viewed with rider=<id>
    assert other.get("/operator/audit").status_code == 403
    login(client, mega.email, MEGA_PW)
    page = client.get("/operator/audit").get_data(as_text=True)
    assert f'href="/operator/riders/{rider.id}"' in page and "op@example.com" in page and "Audit log" in page
    only = client.get(f"/operator/audit?event=denied&user={op.id}").get_data(as_text=True)
    assert "Denied" in only and f"rider={rider.id}" not in only
    assert client.get("/operator/audit?user=not-an-id").status_code == 404


def test_mega_operators_make_more_but_none_can_remove_the_original(app, client, monkeypatch):
    original = make_mega(app, monkeypatch)
    deputy, op = make_user("deputy@example.com"), make_user("op@example.com")
    login(client, "mega@example.com", MEGA_PW)
    client.post(f"/operator/team/{deputy.id}/mega", data={"mega": "1"})
    db.session.refresh(deputy)
    assert deputy.is_super and deputy.super_granted_by == original.id and not deputy.is_original_super

    second = app.test_client()
    login(second, "deputy@example.com")
    assert second.get("/operator/team").status_code == 200 and second.get("/operator/audit").status_code == 200
    second.post(f"/operator/team/{op.id}/mega", data={"mega": "1"})  # a made mega operator can make more
    db.session.refresh(op)
    assert op.is_super
    for path, data in (("mega", {"mega": "0"}), ("active", {"active": "0"}), ("reset-password", {})):
        assert second.post(f"/operator/team/{original.id}/{path}", data=data).status_code == 404  # never the original
    assert second.post(f"/operator/team/{deputy.id}/mega", data={"mega": "0"}).status_code == 404  # nor themself
    db.session.refresh(original)
    assert original.is_super and original.active

    make_mega(app, monkeypatch)  # a restart keeps the mega operators made in the app
    db.session.refresh(deputy)
    assert deputy.is_super
    second.post(f"/operator/team/{op.id}/mega", data={"mega": "0"})
    db.session.refresh(op)
    assert not op.is_super and op.super_granted_by is None
