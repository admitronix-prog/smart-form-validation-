"""SMS notification helper. Never claims delivery without a configured provider and verified phone."""
import json
import urllib.error
import urllib.request
from flask import current_app
from .models import db, SmsNotification


def send_submission_sms(student, application_no: str):
    """
    Attempt to send SMS 1 upon final application submission and record SmsNotification.
    Does not send if student.mobile_verified is False or SMS provider credentials are absent.
    """
    message = (
        f"Your Maatram Scholarship application has been successfully submitted. "
        f"Your Application ID is {application_no}. Our team will contact you if any clarification is required."
    )

    if not student.mobile_verified:
        row = SmsNotification(
            student_id=student.id,
            kind="submission",
            status="skipped_unverified",
            error="Mobile number is not verified.",
        )
        db.session.add(row)
        return row

    url = (current_app.config.get("SMS_PROVIDER_URL") or "").strip()
    api_key = (current_app.config.get("SMS_API_KEY") or "").strip()
    sender_id = (current_app.config.get("SMS_SENDER_ID") or "MAATRM").strip()

    if not url or not api_key:
        row = SmsNotification(
            student_id=student.id,
            kind="submission",
            status="skipped_unconfigured",
            error="SMS gateway is not configured.",
        )
        db.session.add(row)
        return row

    payload = json.dumps({
        "to": student.mobile,
        "sender_id": sender_id,
        "message": message,
    }).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            body = resp.read().decode("utf-8", errors="ignore")
            provider_ref = None
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict):
                    provider_ref = str(parsed.get("id") or parsed.get("ref") or "")[:80] or None
            except ValueError:
                pass
            row = SmsNotification(
                student_id=student.id,
                kind="submission",
                status="submitted",
                provider_ref=provider_ref,
            )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        row = SmsNotification(
            student_id=student.id,
            kind="submission",
            status="failed",
            error=str(exc)[:255],
        )
    db.session.add(row)
    return row
