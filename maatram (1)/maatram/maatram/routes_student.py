import os
import re
from functools import wraps
from flask import (Blueprint, render_template, request, redirect, url_for,
                   session, flash, current_app, abort, send_from_directory)
from .models import (db, Student, Application, ParentDetail, Sibling, Address, AcademicDetail,
                     AcademicSubjectMark, Class12Group, AuditLog, UploadedDocument,
                     ValidationResult)
from .security import encrypt_aadhaar, hash_aadhaar, mask_aadhaar
from .validators import (clean, check_phone, to_decimal, valid_aadhaar, PIN_RE)
from . import services
from . import documents as docs
from . import validation

bp = Blueprint("student", __name__)

SCHOOL_TYPES = ["Government", "Private", "Government-aided"]
SIBLING_ROLES = {"school": "School", "college": "College", "job": "Job"}
FAMILY_SITUATIONS = [
    ("two_parent", "Two parents"),
    ("single_parent", "Single parent"),
    ("no_parent", "No parent / orphan"),
    ("other", "Other / prefer not to say"),
]
YES_NO = ["Yes", "No"]
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
ADDRESS_FIELDS = [("door_no", "Door / House number", 40), ("street", "Street name", 160),
                  ("area", "Village / Area", 120), ("taluk", "Taluk", 80),
                  ("district", "District", 80), ("state", "State", 80)]
DECLARATION_TEXT = (
    "I hereby declare that all the information and documents provided by me are true and "
    "correct to the best of my knowledge. I understand that providing false information may "
    "result in the rejection of my scholarship application, and that once submitted, this "
    "application cannot be edited."
)


# ---------- session & navigation helpers ----------
def current_student():
    sid = session.get("student_id")
    return db.session.get(Student, sid) if sid else None


def student_required(view):
    @wraps(view)
    def wrapper(*a, **kw):
        s = current_student()
        if not s:
            return redirect(url_for("student.entry"))
        return view(s, *a, **kw)
    return wrapper


def editable_or_redirect(app_row):
    """Applications are locked once submitted (spec section 5)."""
    if app_row.status != "draft":
        flash("Your application has been submitted and can no longer be edited.", "error")
        return redirect(url_for("student.dashboard"))
    return None


@bp.context_processor
def inject_student_nav():
    s = current_student()
    if not s:
        return {}
    app_row = services.get_or_create_application(s)
    return {
        "nav_student": s,
        "nav_app": app_row,
        "nav_masked": mask_aadhaar(s.aadhaar_last4),
        "nav_stages": services.progress(app_row),
    }


# ---------- temporary entry (replaces OTP registration/login for now) ----------
@bp.route("/", methods=["GET", "POST"])
def entry():
    if not current_app.config["DEV_SKIP_LOGIN"]:
        return render_template("student/entry_disabled.html"), 503
    errors = {}
    if request.method == "POST":
        mobile = check_phone(request.form.get("mobile"), "mobile", errors, required=True)
        aadhaar = (request.form.get("aadhaar") or "").replace(" ", "")
        existing = Student.query.filter_by(mobile=mobile).first() if mobile else None
        if existing:
            session.clear()
            session["student_id"] = existing.id
            return redirect(url_for("student.dashboard"))
        if not valid_aadhaar(aadhaar):
            errors["aadhaar"] = "Enter a valid 12-digit Aadhaar number."
        elif Student.query.filter_by(aadhaar_hash=hash_aadhaar(aadhaar)).first():
            errors["aadhaar"] = "This Aadhaar number is already registered."
        if not errors:
            s = Student(mobile=mobile, aadhaar_encrypted=encrypt_aadhaar(aadhaar),
                        aadhaar_hash=hash_aadhaar(aadhaar), aadhaar_last4=aadhaar[-4:],
                        mobile_verified=False)
            db.session.add(s)
            db.session.add(AuditLog(actor_type="system", action="dev_student_created"))
            db.session.commit()
            session.clear()
            session["student_id"] = s.id
            return redirect(url_for("student.dashboard"))
    return render_template("student/entry.html", errors=errors)


@bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("student.entry"))


@bp.route("/dashboard")
@student_required
def dashboard(student):
    app_row = services.get_or_create_application(student)
    stages = services.progress(app_row)
    summary = services.application_summary(app_row)
    docs_count = sum(1 for v in summary["documents"].values() if v is not None)
    val_rows = ValidationResult.query.filter_by(application_id=app_row.id).all()
    val_counts = {
        "total": len(val_rows),
        "blocking": sum(1 for r in val_rows if r.status in validation.BLOCKING_STATUSES),
        "advisory": sum(1 for r in val_rows if r.status in validation.ADVISORY_STATUSES),
    }
    return render_template(
        "student/dashboard.html",
        student=student,
        app_row=app_row,
        stages=stages,
        masked=mask_aadhaar(student.aadhaar_last4),
        summary=summary,
        docs_count=docs_count,
        docs_total=len(docs.SLOTS),
        val_counts=val_counts,
        active_step="dashboard",
    )


# ---------- section 1: personal details ----------
def _parse_address(prefix, errors):
    data = {}
    for key, label, mx in ADDRESS_FIELDS:
        data[key] = clean(request.form.get(f"{prefix}_{key}"), mx)
        if not data[key]:
            errors[f"{prefix}_{key}"] = f"{label} is required."
    data["pincode"] = (request.form.get(f"{prefix}_pincode") or "").strip()
    if not PIN_RE.match(data["pincode"]):
        errors[f"{prefix}_pincode"] = "Enter a valid 6-digit PIN code."
    return data


def _parse_siblings(errors):
    f = request.form
    names = f.getlist("sib_name")
    out = []
    for i, name in enumerate(names):
        name = clean(name, 120)
        role = f.getlist("sib_role")[i] if i < len(f.getlist("sib_role")) else ""
        phone_raw = f.getlist("sib_phone")[i] if i < len(f.getlist("sib_phone")) else ""
        get = lambda k: clean((f.getlist(k)[i] if i < len(f.getlist(k)) else ""), 160)
        if not (name or phone_raw or role):
            continue  # fully empty row, ignore
        key = f"sibling_{i}"
        if not name:
            errors[key] = "Sibling name is required."
            continue
        if role not in SIBLING_ROLES:
            errors[key] = "Choose School, College or Job for each sibling."
            continue
        sib = dict(name=name, role=role,
                   phone=check_phone(phone_raw, key, errors))
        if role == "school":
            sib.update(school_name=get("sib_school_name"), class_standard=get("sib_class_standard"))
            need = ["school_name", "class_standard"]
        elif role == "college":
            sib.update(college_name=get("sib_college_name"), course=get("sib_course"),
                       year_of_study=get("sib_year_of_study"))
            need = ["college_name", "course", "year_of_study"]
        else:
            sib.update(organization=get("sib_organization"), designation=get("sib_designation"))
            sib["monthly_income"] = to_decimal(
                f.getlist("sib_monthly_income")[i] if i < len(f.getlist("sib_monthly_income")) else "",
                key, errors, required=True)
            need = ["organization", "designation"]
        if any(not sib.get(n) for n in need):
            errors[key] = "Fill in all details for this sibling."
        out.append(sib)
    return out


@bp.route("/application/personal", methods=["GET", "POST"])
@student_required
def personal(student):
    app_row = services.get_or_create_application(student)
    locked = editable_or_redirect(app_row)
    if locked:
        return locked
    errors = {}
    if request.method == "POST":
        f = request.form
        name = clean(f.get("student_name"), 120)
        if not name:
            errors["student_name"] = "Student name is required."

        dob = clean(f.get("dob"), 20)
        email = clean(f.get("email"), 160)
        if email and not EMAIL_RE.match(email):
            errors["email"] = "Enter a valid email address."
        community = clean(f.get("community"), 60)
        religion = clean(f.get("religion"), 60)
        first_graduate = f.get("first_graduate") if f.get("first_graduate") in YES_NO else ""
        referral_source = clean(f.get("referral_source"), 160)

        valid_fam = {k for k, _ in FAMILY_SITUATIONS}
        family_situation = f.get("family_situation") if f.get("family_situation") in valid_fam else "two_parent"
        guardian_name = clean(f.get("guardian_name"), 120)
        guardian_relation = clean(f.get("guardian_relation"), 60)
        maatram_sibling = f.get("maatram_sibling") if f.get("maatram_sibling") in YES_NO else ""

        parents = {}
        for rel in ("father", "mother"):
            p = dict(name=clean(f.get(f"{rel}_name"), 120),
                     phone=check_phone(f.get(f"{rel}_phone"), f"{rel}_phone", errors),
                     occupation=clean(f.get(f"{rel}_occupation"), 120),
                     income=to_decimal(f.get(f"{rel}_income"), f"{rel}_income", errors))
            if family_situation == "two_parent" and not p["name"]:
                errors[f"{rel}_name"] = f"{rel.capitalize()}'s name is required."
            parents[rel] = p

        if family_situation == "single_parent" and not (parents["father"]["name"] or parents["mother"]["name"]):
            errors["father_name"] = "Enter at least one parent's name for a single-parent household."
        if family_situation == "no_parent" and not guardian_name:
            errors["guardian_name"] = "Guardian's name is required when no parent is listed."

        siblings = _parse_siblings(errors)
        perm = _parse_address("perm", errors)
        same = f.get("same_as_permanent") == "on"
        curr = perm.copy() if same else _parse_address("curr", errors)

        if not errors:
            student.name = name
            student.dob = dob or None
            student.email = email or None
            student.community = community or None
            student.religion = religion or None
            student.first_graduate = first_graduate or None
            student.referral_source = referral_source or None

            app_row.family_situation = family_situation
            app_row.guardian_name = guardian_name or None
            app_row.guardian_relation = guardian_relation or None
            app_row.maatram_sibling = maatram_sibling or None

            for rel, p in parents.items():
                existing_p = ParentDetail.query.filter_by(application_id=app_row.id, relation=rel).first()
                if not p["name"]:
                    if existing_p:
                        db.session.delete(existing_p)
                    continue
                row = existing_p or ParentDetail(application_id=app_row.id, relation=rel)
                for k, v in p.items():
                    setattr(row, k, v)
                db.session.add(row)

            Sibling.query.filter_by(application_id=app_row.id).delete()
            for s in siblings:
                db.session.add(Sibling(application_id=app_row.id, **s))
            for kind, data in (("permanent", perm), ("current", curr)):
                row = Address.query.filter_by(application_id=app_row.id, kind=kind).first() \
                    or Address(application_id=app_row.id, kind=kind)
                for k, v in data.items():
                    setattr(row, k, v)
                row.same_as_permanent = same if kind == "current" else False
                db.session.add(row)
            app_row.personal_saved = True
            validation.clear_validation_cache(app_row)
            db.session.commit()
            flash("Personal details saved.", "success")
            return redirect(url_for("student.academic"))
        flash("Please fix the highlighted fields.", "error")
        form = request.form
        sib_rows = _sibling_rows_from_form(form)
    else:
        form = _personal_form_from_db(student, app_row)
        sib_rows = [dict(name=s.name, phone=s.phone or "", role=s.role, school_name=s.school_name or "",
                         class_standard=s.class_standard or "", college_name=s.college_name or "",
                         course=s.course or "", year_of_study=s.year_of_study or "",
                         organization=s.organization or "", designation=s.designation or "",
                         monthly_income=s.monthly_income if s.monthly_income is not None else "")
                    for s in Sibling.query.filter_by(application_id=app_row.id).order_by(Sibling.id)]
    return render_template("student/personal.html", student=student, app_row=app_row, form=form,
                           errors=errors, sib_rows=sib_rows, roles=SIBLING_ROLES,
                           family_situations=FAMILY_SITUATIONS, yes_no=YES_NO,
                           address_fields=ADDRESS_FIELDS, masked=mask_aadhaar(student.aadhaar_last4),
                           active_step="personal")


def _sibling_rows_from_form(f):
    keys = ["name", "phone", "role", "school_name", "class_standard", "college_name",
            "course", "year_of_study", "organization", "designation", "monthly_income"]
    n = len(f.getlist("sib_name"))
    return [{k: (f.getlist(f"sib_{k}")[i] if i < len(f.getlist(f"sib_{k}")) else "") for k in keys}
            for i in range(n)]


def _personal_form_from_db(student, app_row):
    form = {
        "student_name": student.name or "",
        "dob": student.dob or "",
        "email": student.email or "",
        "community": student.community or "",
        "religion": student.religion or "",
        "first_graduate": student.first_graduate or "",
        "referral_source": student.referral_source or "",
        "family_situation": app_row.family_situation or "two_parent",
        "guardian_name": app_row.guardian_name or "",
        "guardian_relation": app_row.guardian_relation or "",
        "maatram_sibling": app_row.maatram_sibling or "",
    }
    for p in ParentDetail.query.filter_by(application_id=app_row.id):
        form[f"{p.relation}_name"] = p.name
        form[f"{p.relation}_phone"] = p.phone or ""
        form[f"{p.relation}_occupation"] = p.occupation or ""
        form[f"{p.relation}_income"] = p.income if p.income is not None else ""
    for a in Address.query.filter_by(application_id=app_row.id):
        pre = "perm" if a.kind == "permanent" else "curr"
        for k, _, _ in ADDRESS_FIELDS:
            form[f"{pre}_{k}"] = getattr(a, k)
        form[f"{pre}_pincode"] = a.pincode
        if a.kind == "current" and a.same_as_permanent:
            form["same_as_permanent"] = "on"
    return form


# ---------- section 2: academic details ----------
def _parse_school_block(prefix, errors):
    f = request.form
    d = dict(school_name=clean(f.get(f"{prefix}_school_name")),
             school_type=f.get(f"{prefix}_school_type", ""),
             school_address=clean(f.get(f"{prefix}_school_address"), 255),
             board=clean(f.get(f"{prefix}_board"), 80))
    for k, label in (("school_name", "School name"), ("school_address", "School address"),
                     ("board", "Education board")):
        if not d[k]:
            errors[f"{prefix}_{k}"] = f"{label} is required."
    if d["school_type"] not in SCHOOL_TYPES:
        errors[f"{prefix}_school_type"] = "Choose a school type."
    try:
        d["year_of_passing"] = int(f.get(f"{prefix}_year_of_passing", ""))
        if not 2000 <= d["year_of_passing"] <= 2100:
            raise ValueError
    except ValueError:
        errors[f"{prefix}_year_of_passing"] = "Enter a valid year of passing."
        d["year_of_passing"] = None
    return d


def _parse_marks(prefix, subjects, errors):
    """subjects: list of (name, max_marks). Marks are validated against each subject's maximum."""
    rows = []
    for i, (name, mx) in enumerate(subjects):
        key = f"{prefix}_marks_{i}"
        raw = (request.form.get(key) or "").strip()
        if raw == "":
            errors[key] = "Enter marks."
            continue
        m = to_decimal(raw, key, errors, required=True)
        if m is not None and m > mx:
            errors[key] = f"Marks cannot exceed {mx}."
        elif m is not None:
            rows.append((name, m, mx))
    return rows


def _save_academic(app_row, level, block, mark_rows, group_id=None, teacher_name=None, teacher_phone=None):
    ad = AcademicDetail.query.filter_by(application_id=app_row.id, level=level).first() \
        or AcademicDetail(application_id=app_row.id, level=level)
    for k, v in block.items():
        setattr(ad, k, v)
    ad.group_id = group_id
    ad.class_teacher_name = teacher_name
    ad.class_teacher_phone = teacher_phone
    ad.marks.clear()
    db.session.flush()
    for name, m, mx in mark_rows:
        ad.marks.append(AcademicSubjectMark(subject_name=name, marks=m, max_marks=mx))
    db.session.add(ad)


@bp.route("/application/academic", methods=["GET", "POST"])
@student_required
def academic(student):
    app_row = services.get_or_create_application(student)
    locked = editable_or_redirect(app_row)
    if locked:
        return locked
    c10_max = services.class10_max_marks()
    c10_subjects = [(s, c10_max) for s in current_app.config["CLASS10_SUBJECTS"]]
    groups = services.active_groups()
    errors, form = {}, {}
    which = request.form.get("section")

    if request.method == "POST" and which == "class10":
        block = _parse_school_block("c10", errors)
        rows = _parse_marks("c10", c10_subjects, errors)
        if not errors:
            _save_academic(app_row, "class10", block, rows)
            app_row.class10_saved = True
            validation.clear_validation_cache(app_row)
            db.session.commit()
            flash("Class 10 details saved.", "success")
            return redirect(url_for("student.academic") + "#class12")
        form = request.form
        flash("Please fix the highlighted fields in Class 10.", "error")

    elif request.method == "POST" and which == "class12":
        block = _parse_school_block("c12", errors)
        teacher_name = clean(request.form.get("c12_class_teacher_name"), 120) or None
        teacher_phone = check_phone(request.form.get("c12_class_teacher_phone"), "c12_class_teacher_phone", errors)
        group = None
        try:
            group = db.session.get(Class12Group, int(request.form.get("c12_group", "")))
        except ValueError:
            pass
        if not group or not group.active:
            errors["c12_group"] = "Choose your Class 12 group."
            rows = []
        else:
            rows = _parse_marks("c12", [(s.subject_name, s.max_marks) for s in group.subjects], errors)
        if not errors:
            _save_academic(
                app_row, "class12", block, rows,
                group_id=group.id, teacher_name=teacher_name, teacher_phone=teacher_phone,
            )
            app_row.class12_saved = True
            validation.clear_validation_cache(app_row)
            db.session.commit()
            flash("Class 12 details saved.", "success")
            return redirect(url_for("student.documents") if app_row.class10_saved else url_for("student.academic"))
        form = request.form
        flash("Please fix the highlighted fields in Class 12.", "error")

    # GET (or failed POST of the other section): fill from the database
    saved = {}
    for level, pre in (("class10", "c10"), ("class12", "c12")):
        ad = AcademicDetail.query.filter_by(application_id=app_row.id, level=level).first()
        if not ad:
            continue
        for k in ("school_name", "school_type", "school_address", "board", "year_of_passing"):
            saved[f"{pre}_{k}"] = getattr(ad, k)
        for i, m in enumerate(sorted(ad.marks, key=lambda x: x.id)):
            saved[f"{pre}_marks_{i}"] = format(m.marks.normalize(), "f")
        if ad.group_id:
            saved["c12_group"] = str(ad.group_id)
        if level == "class12":
            saved["c12_class_teacher_name"] = ad.class_teacher_name or ""
            saved["c12_class_teacher_phone"] = ad.class_teacher_phone or ""
    merged = {**saved, **{k: form.get(k) for k in form}} if form else saved
    group_map = {str(g.id): [{"name": s.subject_name, "max": s.max_marks} for s in g.subjects]
                 for g in groups}
    return render_template("student/academic.html", student=student, app_row=app_row, form=merged,
                           errors=errors, c10_subjects=c10_subjects, groups=groups,
                           group_map=group_map, school_types=SCHOOL_TYPES, active_step="academic")


# ---------- section 3: document upload (per-candidate folder) ----------
@bp.route("/application/documents")
@student_required
def documents(student):
    app_row = services.get_or_create_application(student)
    locked = editable_or_redirect(app_row)
    if locked:
        return locked
    current_docs = services.documents_by_slot(app_row)
    all_uploaded = all(current_docs.values())
    return render_template("student/documents.html", student=student, app_row=app_row,
                           slots=docs.SLOTS, current=current_docs,
                           class12_choices=docs.CLASS12_CHOICES,
                           all_uploaded=all_uploaded, active_step="documents")


@bp.route("/application/documents/<slot_key>", methods=["POST"])
@student_required
def upload_document(student, slot_key):
    if slot_key not in docs.SLOTS:
        abort(404)
    app_row = services.get_or_create_application(student)
    locked = editable_or_redirect(app_row)
    if locked:
        return locked
    slot = docs.SLOTS[slot_key]
    back = redirect(url_for("student.documents") + f"#slot-{slot_key}")

    file = request.files.get("file")
    data = file.read() if file and file.filename else b""
    if not data:
        flash(f"{slot['label']}: choose a file before uploading.", "error")
        return back
    doc_type = slot["types"][0]
    if slot_key == "class12":
        doc_type = request.form.get("class12_kind", "")
        if doc_type not in docs.CLASS12_CHOICES:
            flash("Class 12: choose whether this is a marksheet or a result webpage.", "error")
            return back
    try:
        fmt = docs.validate_upload(slot_key, data)
    except docs.UploadError as e:
        flash(f"{slot['label']}: {e}", "error")
        return back

    notes = []
    if slot_key == "photo":
        try:
            notes = docs.photo_quality_notes(data)
        except Exception:
            notes = ["We could not check the photograph quality. Please make sure it is clear."]

    folder = current_app.config["UPLOAD_FOLDER"]
    subdir = docs.candidate_subdir(student)
    stored = docs.store_file(folder, data, fmt, subdir=subdir)
    old = UploadedDocument.query.filter(UploadedDocument.application_id == app_row.id,
                                        UploadedDocument.doc_type.in_(slot["types"])).all()
    old_names = [o.stored_name for o in old]
    try:
        for o in old:
            db.session.delete(o)
        db.session.flush()
        db.session.add(UploadedDocument(
            application_id=app_row.id, doc_type=doc_type,
            original_name=clean(os.path.basename(file.filename), 255) or "upload",
            stored_name=stored, mime_type=docs.MIME[fmt], size_bytes=len(data),
            quality_note=" ".join(notes)[:255] or None))
        validation.clear_validation_cache(app_row)
        db.session.add(AuditLog(actor_type="student", actor_id=student.id,
                                action="document_uploaded", detail=f"{slot_key}:{subdir}"))
        db.session.commit()
    except Exception:
        db.session.rollback()
        docs.delete_file(folder, stored)
        flash("Something went wrong while saving the file. Please try again.", "error")
        return back
    for n in old_names:
        docs.delete_file(folder, n)

    if notes:
        flash(f"{slot['label']} uploaded. Note: " + " ".join(notes) +
              " You can keep it or upload a clearer one.", "warning")
    else:
        flash(f"{slot['label']} uploaded.", "success")
    return back


@bp.route("/documents/<int:doc_id>/view")
@student_required
def view_document(student, doc_id):
    """Only the owner may open a file. Admin access is added with the admin portal."""
    app_row = services.get_or_create_application(student)
    doc = db.session.get(UploadedDocument, doc_id)
    if not doc or doc.application_id != app_row.id:
        abort(404)
    try:
        full_path = docs.resolve_stored_path(current_app.config["UPLOAD_FOLDER"], doc.stored_name)
    except docs.UploadError:
        abort(404)
    if not os.path.isfile(full_path):
        abort(404)
    resp = send_from_directory(os.path.dirname(full_path), os.path.basename(full_path),
                               mimetype=doc.mime_type, as_attachment=False)
    resp.headers["Cache-Control"] = "private, no-store"
    return resp


# ---------- section 4: data & OCR document validation (eng+tam) ----------
@bp.route("/application/validation", methods=["GET", "POST"])
@student_required
def validate_application(student):
    app_row = services.get_or_create_application(student)
    locked = editable_or_redirect(app_row)
    if locked:
        return locked

    force_ocr = request.method == "POST"
    report = validation.run_validation(app_row, force_ocr=force_ocr, persist=True)

    if request.method == "POST":
        if report["passed"] and report["counts"]["advisory"] == 0:
            flash("All data and document validation checks passed! You can proceed to declaration.", "success")
        elif report["passed"]:
            flash("Required sections are complete. Please review the highlighted advisories below before submitting.", "warning")
        else:
            flash("Some required items are missing or incomplete. Please fix them before submitting.", "error")
        return redirect(url_for("student.validate_application"))

    summary = services.application_summary(app_row)
    grouped = {
        "personal": [c for c in report["checks"] if c["category"] == "personal"],
        "academic": [c for c in report["checks"] if c["category"] == "academic"],
        "documents": [c for c in report["checks"] if c["category"] == "documents"],
        "ocr": [c for c in report["checks"] if c["category"] == "ocr"],
    }
    return render_template(
        "student/validation.html",
        student=student,
        app_row=app_row,
        report=report,
        grouped=grouped,
        summary=summary,
        slots=docs.SLOTS,
        ocr_langs=current_app.config.get("OCR_LANGUAGES", "eng+tam"),
        active_step="validation",
    )


# ---------- section 5: declaration & final submission ----------
@bp.route("/application/submit", methods=["GET", "POST"])
@student_required
def submit_application(student):
    app_row = services.get_or_create_application(student)
    if app_row.status != "draft":
        if request.method == "POST":
            return editable_or_redirect(app_row)
        return redirect(url_for("student.receipt"))

    report = validation.run_validation(app_row, force_ocr=False, persist=True)
    if not report["passed"]:
        flash("Please complete all required sections and resolve blocking issues before final submission.", "error")
        return redirect(url_for("student.validate_application"))

    error = None
    if request.method == "POST":
        accepted = request.form.get("declaration_accepted") == "on"
        if not accepted:
            error = "You must accept the declaration before submitting your application."
            flash(error, "error")
        else:
            app_no, _sms_row = services.submit_application(app_row, student)
            flash(f"Your application has been submitted! Application ID: {app_no}.", "success")
            return redirect(url_for("student.receipt"))

    summary = services.application_summary(app_row)
    return render_template(
        "student/submit.html",
        student=student,
        app_row=app_row,
        report=report,
        summary=summary,
        slots=docs.SLOTS,
        declaration_text=DECLARATION_TEXT,
        error=error,
        active_step="submit",
    )


@bp.route("/application/receipt")
@student_required
def receipt(student):
    app_row = services.get_or_create_application(student)
    if app_row.status == "draft":
        flash("Your application has not been submitted yet.", "warning")
        return redirect(url_for("student.dashboard"))

    summary = services.application_summary(app_row)
    val_rows = ValidationResult.query.filter_by(application_id=app_row.id).all()
    return render_template(
        "student/receipt.html",
        student=student,
        app_row=app_row,
        summary=summary,
        slots=docs.SLOTS,
        declaration_text=DECLARATION_TEXT,
        val_rows=val_rows,
        active_step="receipt",
    )
