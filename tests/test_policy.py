"""Authorization: no login and the wrong market both fail."""

import re
import uuid

import pytest

from app.policy import PUBLIC_ENDPOINTS, safe_next

from .conftest import login, make_rider, make_user


def routes(app, prefix=""):
    """Every route in the app, with any id filled by a random UUID."""
    for rule in app.url_map.iter_rules():
        if rule.endpoint in PUBLIC_ENDPOINTS or not rule.endpoint.startswith(prefix):
            continue
        url = re.sub(r"<uuid:\w+>", str(uuid.uuid4()), rule.rule)
        url = re.sub(r"<any\(([\w-]+)[^>]*\):\w+>", r"\1", url)  # the first allowed value
        method = "GET" if "GET" in rule.methods else "POST"
        yield rule.endpoint, method, url


def test_every_route_needs_login(app, client):
    checked = list(routes(app))
    assert len(checked) >= 6
    for endpoint, method, url in checked:
        response = client.open(url, method=method)
        assert response.status_code == 302, endpoint
        assert response.headers["Location"].startswith("/login"), endpoint


def test_there_are_no_rider_pages(app):
    assert not [rule.rule for rule in app.url_map.iter_rules() if not rule.endpoint.startswith(("operator.", "auth.", "static", "health"))]


def test_operator_cannot_reach_rider_in_another_market(client):
    other = make_rider("Other Market Rider", market="KSA")
    make_user("op@example.com", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/riders/{other.id}").status_code == 404
    assert client.get(f"/operator/riders/{other.id}/question").status_code == 404
    assert "Other Market Rider" not in client.get("/operator/riders").get_data(as_text=True)


@pytest.mark.parametrize("target, expected", [
    ("/operator/", "/operator/"),
    ("//evil.example", None),
    ("/\\evil.example", None),
    ("https://evil.example/", None),
    ("evil.example", None),
    ("", None),
    (None, None),
])
def test_safe_next(target, expected):
    assert safe_next(target) == expected
