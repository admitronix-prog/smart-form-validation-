"""Business logic shared by routes. Keeps routes thin and DB-portable."""
from decimal import Decimal
from flask import current_app
from sqlalchemy.exc import IntegrityError
from .models import (
    db, AppSetting, Application, ApplicationSequence, ApplicationStatusHistory,
    AuditLog, Class12Group, ParentDetail, Sibling, Address, AcademicDetail, now,
)
from .validators import totals
from .security import mask_aadhaar


def get_setting(key, default=None):
    row = db.session.get(AppSetting, key)
    return row.value if row else default


def set_setting(key, value):
    row = db.session.get(AppSetting, key)
    if row:
        row.value = str(value)
    else:
        db.session.add(AppSetting(key=key, value=str(value)))


def scholarship_year():
    return get_setting("scholarship_year", current_app.config["DEFAULT_SCHOLARSHIP_YEAR"])


def class10_max_marks():
    return int(get_setting("class10_max_marks", current_app.config["DEFAULT_CLASS10_MAX_MARKS"]))


def get_or_create_application(student):
    app_row = Application.query.filter_by(student_id=student.id).first()
    if not app_row:
        app_row = Application(student_id=student.id, scholarship_year=scholarship_year())
        db.session.add(app_row)
        db.session.commit()
    return app_row


def active_groups():
    return Class12Group.query.filter_by(active=True).order_by(Class12Group.name).all()


def documents_by_slot(app_row):
    """Map slot key -> UploadedDocument (or missing)."""
    from .documents import SLOTS
    from .models import UploadedDocument
    docs = UploadedDocument.query.filter_by(application_id=app_row.id).all()
    out = {}
    for key, slot in SLOTS.items():
        out[key] = next((d for d in docs if d.doc_type in slot["types"]), None)
    return out


def next_application_no(year: str) -> str:
    """Atomically increment ApplicationSequence for `year` and format MAA-YYYY-000001."""
    seq = db.session.get(ApplicationSequence, year)
    if not seq:
        try:
            with db.session.begin_nested():
                db.session.add(ApplicationSequence(year=year, last_number=0))
                db.session.flush()
        except IntegrityError:
            pass

    db.session.execute(
        db.update(ApplicationSequence)
        .where(ApplicationSequence.year == year)
        .values(last_number=ApplicationSequence.last_number + 1)
    )
    db.session.expire_all()
    seq = db.session.get(ApplicationSequence, year)
    return f"MAA-{year}-{seq.last_number:06d}"


def submit_application(app_row, student):
    """
    Finalize and lock an application in a single database transaction.
    Assumes validation has already passed and declaration was accepted.
    """
    from . import sms

    app_no = next_application_no(app_row.scholarship_year)
    from_status = app_row.status
    app_row.application_no = app_no
    app_row.declaration_accepted = True
    app_row.status = "submitted"
    app_row.submitted_at = now()

    db.session.add(ApplicationStatusHistory(
        application_id=app_row.id,
        from_status=from_status,
        to_status="submitted",
    ))
    db.session.add(AuditLog(
        actor_type="student",
        actor_id=student.id,
        action="application_submitted",
        detail=app_no,
    ))
    sms_row = sms.send_submission_sms(student, app_no)
    db.session.commit()
    return app_no, sms_row


def _engineering_cutoff(marks):
    by_name = {m.subject_name.lower().strip(): m.marks for m in marks}
    math_m = by_name.get("mathematics") or by_name.get("maths") or by_name.get("math")
    phy_m = by_name.get("physics")
    che_m = by_name.get("chemistry")
    if math_m is not None and phy_m is not None and che_m is not None:
        cutoff = math_m + (phy_m / Decimal(2)) + (che_m / Decimal(2))
        return format(cutoff.quantize(Decimal("0.1")), "f")
    return None


def application_summary(app_row):
    """Assemble full structured data for review, validation, dashboard, and receipt views."""
    student = app_row.student
    parents = {p.relation: p for p in ParentDetail.query.filter_by(application_id=app_row.id).all()}
    siblings = Sibling.query.filter_by(application_id=app_row.id).order_by(Sibling.id).all()
    addresses = {a.kind: a for a in Address.query.filter_by(application_id=app_row.id).all()}

    academics = {}
    for level in ("class10", "class12"):
        ad = AcademicDetail.query.filter_by(application_id=app_row.id, level=level).first()
        if not ad:
            continue
        marks = sorted(ad.marks, key=lambda m: m.id)
        obt, mx, pct = totals([(m.marks, m.max_marks) for m in marks])
        academics[level] = {
            "detail": ad,
            "marks": marks,
            "obtained": format(obt.normalize(), "f"),
            "max": str(mx),
            "percentage": str(pct),
            "cutoff": _engineering_cutoff(marks) if level == "class12" else None,
        }

    return {
        "student": student,
        "masked_aadhaar": mask_aadhaar(student.aadhaar_last4),
        "parents": parents,
        "siblings": siblings,
        "addresses": addresses,
        "academics": academics,
        "documents": documents_by_slot(app_row),
    }


def progress(app_row):
    """Return ordered stage list with done flags."""
    from . import validation

    academic_done = bool(app_row.class10_saved and app_row.class12_saved)
    docs_done = all(documents_by_slot(app_row).values())
    val_done = validation.is_validation_passed(app_row)
    return [
        ("Personal details", bool(app_row.personal_saved)),
        ("Academic details", academic_done),
        ("Document upload", docs_done),
        ("Validation", val_done),
        ("Declaration", app_row.status != "draft"),
    ]
