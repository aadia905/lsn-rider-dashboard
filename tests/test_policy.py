"""Authorization: wrong role, wrong market and wrong rider all fail."""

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
        url = re.sub(r"<int:\w+>", "1", url)
        url = re.sub(r"<any\((\w+)[^>]*>", r"\1", url)  # e.g. approve/reject: the first choice
        method = "GET" if "GET" in rule.methods else "POST"
        yield rule.endpoint, method, url


def test_every_route_needs_login(app, client):
    checked = list(routes(app))
    assert len(checked) >= 6
    for endpoint, method, url in checked:
        response = client.open(url, method=method)
        assert response.status_code == 302, endpoint
        assert response.headers["Location"].startswith("/login"), endpoint


def test_rider_gets_403_on_every_operator_page(app, client):
    rider = make_rider()
    make_user("rider@example.com", rider=rider)
    login(client, "rider@example.com")
    checked = list(routes(app, "operator."))
    assert len(checked) >= 3
    for endpoint, method, url in checked:
        assert client.open(url, method=method).status_code == 403, endpoint


def test_operator_gets_403_on_rider_pages(client):
    make_user("op@example.com", role="operator")
    login(client, "op@example.com")
    assert client.get("/me/").status_code == 403


def test_operator_cannot_reach_rider_in_another_market(client):
    other = make_rider("Other Market Rider", market="KSA")
    make_user("op@example.com", role="operator", markets=("UAE",))
    login(client, "op@example.com")
    assert client.get(f"/operator/riders/{other.id}/login").status_code == 404
    assert client.get(f"/operator/riders/{other.id}/reset-password").status_code == 404
    assert client.post(f"/operator/riders/{other.id}/reset-password").status_code == 404
    assert "Other Market Rider" not in client.get("/operator/").get_data(as_text=True)


def test_rider_sees_only_their_own_page(client):
    me, other = make_rider("Rider Me"), make_rider("Rider Other")
    make_user("me@example.com", rider=me)
    make_user("other@example.com", rider=other)
    login(client, "me@example.com")
    for url in ("/me/", f"/me/?rider_id={other.id}", f"/me/?id={other.id}"):
        page = client.get(url).get_data(as_text=True)
        assert "Rider Me" in page and "Rider Other" not in page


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
