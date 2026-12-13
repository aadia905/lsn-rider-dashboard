from datetime import date

# (upper bound in days, bucket, status word). Each document falls in exactly one bucket.
BUCKETS = [
    (-1, "expired", "Expired"),
    (30, "30", "Renew now"),
    (60, "60", "Due soon"),
    (90, "90", "Upcoming"),
]


def bucket(expiry_date: date, today: date) -> tuple[str, str]:
    """Urgency of an expiry date: expired (< today), 0–30, 31–60, 61–90 days, or later."""
    days = (expiry_date - today).days
    for upper, key, word in BUCKETS:
        if days <= upper:
            return key, word
    return "later", "Valid"


def days_left_text(expiry_date: date, today: date) -> str:
    days = (expiry_date - today).days
    if days < 0:
        return f"{-days} day{'s' if days != -1 else ''} ago"
    if days == 0:
        return "Today"
    return f"{days} day{'s' if days != 1 else ''} left"
