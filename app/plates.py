"""Number plate formats per market, so a plate typed in a form, a CSV or a search is checked and stored one way.

UAE: an emirate code then 1-5 digits. The code is a letter, a doubled letter (Dubai: AA, BB...) or a number 1-50
(Abu Dhabi, Sharjah). Stored as B87444, AA1234, or 1-12345 (a dash, since a number code runs into the plate number).
KSA: three of the 17 Latin letters printed on Saudi plates, and 1-4 digits. Stored letters first: ABJ1234.
"""
import re

KSA_LETTERS = "ABDEGHJKLNRSTUVXZ"
RULES = {
    "UAE": (re.compile(r"(?:([A-Z])\1?|[1-9]|[1-4]\d|50)"), re.compile(r"\d{1,5}")),
    "KSA": (re.compile(f"[{KSA_LETTERS}]{{3}}"), re.compile(r"\d{1,4}")),
}
CODE_HINT = {
    "UAE": "A letter (B), a doubled letter (AA), or the emirate's number (1 to 50).",
    "KSA": f"Three letters from {' '.join(KSA_LETTERS)}.",
}
NUMBER_HINT = {"UAE": "Use 1 to 5 digits.", "KSA": "Use 1 to 4 digits."}


def code_ok(market: str, code: str) -> bool:
    return bool(RULES[market][0].fullmatch(code))


def number_ok(market: str, number: str) -> bool:
    return bool(RULES[market][1].fullmatch(number))


def join(market: str, code: str, number: str) -> str | None:
    """The stored plate, or None if code and number don't fit the market."""
    if not (code_ok(market, code) and number_ok(market, number)):
        return None
    return f"{code}-{number}" if code.isdigit() else f"{code}{number}"


def split(identifier: str) -> tuple[str, str] | None:
    """A stored plate back into (code, number), for prefilling a form."""
    match = re.fullmatch(r"(\d{1,2})-(\d+)|([A-Z]{1,3})(\d+)", identifier or "")
    return (match[1], match[2]) if match and match[1] else (match[3], match[4]) if match else None


def parse(market: str, text: str) -> str | None:
    """Free text ("B 87444", "1-12345", "1234 ABJ") into the stored plate, or None."""
    parts = re.findall(r"[A-Z]+|\d+", (text or "").upper())
    if len(parts) != 2:
        return None
    first, second = parts
    if first.isdigit() and not second.isdigit():
        first, second = second, first  # KSA plates are often written digits first
    return join(market, first, second)
