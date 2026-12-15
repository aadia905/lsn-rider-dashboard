import base64
import os
from datetime import date

import pytest

from app import create_app
from app.auth import hasher
from app.models import OperatorMarket, Rider, User, db

PASSWORD = "correct horse battery"


@pytest.fixture
def app():
    app = create_app({
        "TESTING": True,
        "SECRET_KEY": "test-" * 8,
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "DATA_ENCRYPTION_KEY": base64.urlsafe_b64encode(os.urandom(32)).decode(),
        "WTF_CSRF_ENABLED": False,
        "RATELIMIT_ENABLED": False,
        "SESSION_COOKIE_SECURE": False,
    })
    with app.app_context():
        db.create_all()
        yield app


@pytest.fixture
def client(app):
    return app.test_client()


def make_rider(name="Test Rider", market="UAE") -> Rider:
    rider = Rider(full_name=name, market=market, nationality="Testland", deployment_date=date(2026, 1, 1))
    db.session.add(rider)
    db.session.commit()
    return rider


def make_user(email, role="rider", rider=None, markets=("UAE",), password=PASSWORD, must_change=False) -> User:
    user = User(email=email, role=role, rider=rider, password_hash=hasher.hash(password), must_change_password=must_change)
    if role == "operator":
        user.operator_markets = [OperatorMarket(market=m) for m in markets]
    db.session.add(user)
    db.session.commit()
    return user


def login(client, email, password=PASSWORD, **kwargs):
    return client.post("/login", data={"email": email, "password": password}, **kwargs)


def rule(kind, label, **params):
    """A card rule built by the presets; the card helpers number the positions."""
    from app.models import RateRule
    from app.ratecards import build
    formula, after_mg = build(kind, params)
    return RateRule(position=0, kind=kind, label=label, params=params, formula=formula, after_mg=after_mg)


def numbered(rules):
    for i, r in enumerate(rules):
        r.position = i
    return list(rules)


def sample_card(market="UAE", mode="biker", client_name="Client A (fake)", effective_from=date(2026, 1, 1)):
    """The build pack's invented sample card for the mode, on a new client. Every figure is made up."""
    from decimal import Decimal
    from app.models import CURRENCY, Client, RateCard
    tiers = {"biker": "300 8\n450 9\n10", "cyclist": "350 6.50\n500 7.25\n8"}[mode]
    rules = [rule("tiers", "Orders", figure="orders", tiers=tiers, mode="whole")]
    if mode == "biker":
        rules.append(rule("fuel_per_order", "Fuel per order", amount="0.45"))
    client = Client(market=market, name=client_name)
    card = RateCard(market=market, client=client, mode=mode, effective_from=effective_from, currency=CURRENCY[market],
                    minimum_guarantee=Decimal("3200" if mode == "biker" else "2400"), mg_min_days=24, rules=numbered(rules))
    db.session.add(card)
    db.session.commit()
    return card
