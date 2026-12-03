import re
from decimal import Decimal, InvalidOperation

MOBILE_RE = re.compile(r"^[6-9]\d{9}$")
PIN_RE = re.compile(r"^\d{6}$")
AADHAAR_RE = re.compile(r"^\d{12}$")


def clean(value, max_len=160):
    """Trim and collapse whitespace. Output escaping is left to Jinja autoescape."""
    return re.sub(r"\s+", " ", (value or "").strip())[:max_len]


def valid_aadhaar(n):
    """Format check only (12 digits, no leading 0/1). This is NOT UIDAI verification."""
    return bool(AADHAAR_RE.match(n)) and n[0] not in "01"


def to_decimal(value, field, errors, required=False, max_value=Decimal("99999999")):
    value = (value or "").strip().replace(",", "")
    if not value:
        if required:
            errors[field] = "This field is required."
        return None
    try:
        d = Decimal(value)
    except InvalidOperation:
        errors[field] = "Enter a valid number."
        return None
    if d < 0 or d > max_value:
        errors[field] = "Enter a value of 0 or more."
        return None
    return d


def check_phone(value, field, errors, required=False):
    value = (value or "").strip()
    if not value:
        if required:
            errors[field] = "Mobile number is required."
        return None
    if not MOBILE_RE.match(value):
        errors[field] = "Enter a valid 10-digit mobile number."
        return None
    return value


def totals(marks):
    """marks: iterable of (marks, max_marks). Returns (obtained, maximum, percentage)."""
    obtained = sum((Decimal(str(m)) for m, _ in marks), Decimal(0))
    maximum = sum((Decimal(str(x)) for _, x in marks), Decimal(0))
    pct = (obtained / maximum * 100).quantize(Decimal("0.01")) if maximum else Decimal(0)
    return obtained, maximum, pct
