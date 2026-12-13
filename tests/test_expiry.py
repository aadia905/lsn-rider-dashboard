from datetime import date, timedelta

import pytest

from app.expiry import bucket, days_left_text

TODAY = date(2026, 12, 14)


@pytest.mark.parametrize("days, expected", [
    (-30, "expired"), (-1, "expired"),
    (0, "30"), (1, "30"), (30, "30"),
    (31, "60"), (60, "60"),
    (61, "90"), (90, "90"),
    (91, "later"), (400, "later"),
])
def test_bucket_edges(days, expected):
    assert bucket(TODAY + timedelta(days=days), TODAY)[0] == expected


@pytest.mark.parametrize("days, text", [(-2, "2 days ago"), (-1, "1 day ago"), (0, "Today"), (1, "1 day left"), (12, "12 days left")])
def test_days_left_text(days, text):
    assert days_left_text(TODAY + timedelta(days=days), TODAY) == text
