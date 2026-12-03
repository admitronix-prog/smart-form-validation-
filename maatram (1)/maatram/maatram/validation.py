"""Application data & OCR document validation engine."""
import json
import os
from decimal import Decimal, InvalidOperation
from flask import current_app, url_for
from PIL import Image, UnidentifiedImageError
from .models import (
    db, ParentDetail, Sibling, Address, AcademicDetail, Class12Group,
    OcrResult, ValidationResult, AuditLog,
)
from .validators import PIN_RE, MOBILE_RE, totals
from .security import mask_aadhaar
from . import documents as docs
from . import ocr
from . import services


BLOCKING_STATUSES = {"missing"}
ADVISORY_STATUSES = {"mismatch", "ocr_failed", "pending_review"}


def _trunc(val, limit=255):
    if val is None:
        return None
    s = str(val)
    return s[:limit] if len(s) <= limit else s[: limit - 3] + "..."


def _check(category, field_name, label, status, message, entered=None, extracted=None,
           document_id=None, fix_endpoint=None, fix_anchor=None):
    fix_url = None
    if fix_endpoint:
        fix_url = url_for(fix_endpoint) + (f"#{fix_anchor}" if fix_anchor else "")
    return {
        "category": category,
        "field_name": field_name[:60],
        "label": label,
        "status": status,
        "message": message,
        "entered_value": _trunc(entered),
        "extracted_value": _trunc(extracted),
        "document_id": document_id,
        "fix_url": fix_url,
        "blocking": status in BLOCKING_STATUSES,
    }


def _verify_file_on_disk(slot_key, doc, upload_folder):
    try:
        path = docs.resolve_stored_path(upload_folder, doc.stored_name)
    except docs.UploadError:
        return False, "Invalid stored document path. Please upload it again."
    if not os.path.isfile(path):
        return False, "Uploaded file is missing from storage. Please upload it again."
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError:
        return False, "Uploaded file could not be read. Please upload it again."
    if not data:
        return False, "Uploaded file is empty. Please upload it again."
    fmt = docs.sniff_format(data[:16])
    if fmt is None or fmt not in docs.SLOTS[slot_key]["formats"]:
        return False, "Stored file format is invalid. Please upload it again."
    if fmt in ("jpg", "png"):
        try:
            with Image.open(path) as im:
                im.verify()
        except (UnidentifiedImageError, Exception):
            return False, "Image file appears damaged. Please upload it again."
    return True, None


def _get_or_run_ocr(doc, upload_folder, student_name, subjects=None, force_ocr=False):
    existing = (
        OcrResult.query.filter_by(document_id=doc.id)
        .order_by(OcrResult.id.desc())
        .first()
    )
    if existing and not force_ocr:
        try:
            extracted = json.loads(existing.extracted_json) if existing.extracted_json else {}
        except ValueError:
            extracted = {}
        return existing, extracted

    res = ocr.process_document_ocr(doc, upload_folder, student_name=student_name, subjects=subjects)
    row = OcrResult(
        document_id=doc.id,
        status=res["status"],
        raw_text=res["raw_text"],
        extracted_json=ocr.serialize_extracted(res["extracted"]),
        error=res["error"],
    )
    db.session.add(row)
    db.session.flush()
    return row, res["extracted"]


def _numeric_equal(a, b):
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, TypeError, ValueError):
        return str(a).strip() == str(b).strip()


def _validate_marksheet_ocr(category, level_label, doc, ad, extracted, fix_endpoint, fix_anchor):
    items = []
    student_name = ad.application.student.name if hasattr(ad, "application") and ad.application else ""
    years = extracted.get("years") or []
    totals_found = extracted.get("totals_found") or []
    subj_map = extracted.get("subjects") or {}
    name_ok = extracted.get("student_name_matched")

    # 1. Student name check
    if name_ok is False:
        items.append(_check(
            category, f"{ad.level}_ocr_name", f"{level_label} — Student name",
            "mismatch",
            f"The student name on the {level_label.lower()} document could not be matched with '{student_name}'. Please verify.",
            entered=student_name, extracted="Not matched in document",
            document_id=doc.id, fix_endpoint=fix_endpoint, fix_anchor=fix_anchor,
        ))
    elif name_ok is True:
        items.append(_check(
            category, f"{ad.level}_ocr_name", f"{level_label} — Student name",
            "match",
            f"Student name matches the uploaded {level_label.lower()} document.",
            entered=student_name, extracted=student_name,
            document_id=doc.id,
        ))

    # 2. Passing year check
    if years:
        y_str = str(ad.year_of_passing)
        if y_str in years:
            items.append(_check(
                category, f"{ad.level}_ocr_year", f"{level_label} — Passing year",
                "match",
                f"Year of passing ({y_str}) matches the uploaded document.",
                entered=y_str, extracted=", ".join(years),
                document_id=doc.id,
            ))
        else:
            items.append(_check(
                category, f"{ad.level}_ocr_year", f"{level_label} — Passing year",
                "mismatch",
                f"Entered passing year ({y_str}) does not match the year(s) found on the document ({', '.join(years)}).",
                entered=y_str, extracted=", ".join(years),
                document_id=doc.id, fix_endpoint="student.academic", fix_anchor=fix_anchor,
            ))

    # 3. Subject marks comparison
    had_subject_mismatch = False
    for m in sorted(ad.marks, key=lambda x: x.id):
        if m.subject_name in subj_map:
            ext_val = subj_map[m.subject_name]
            ent_val = format(m.marks.normalize(), "f")
            if _numeric_equal(ent_val, ext_val):
                items.append(_check(
                    category, f"{ad.level}_ocr_subj_{m.subject_name[:20]}",
                    f"{level_label} — {m.subject_name}",
                    "match",
                    f"Marks for {m.subject_name} ({ent_val}) match the uploaded document.",
                    entered=ent_val, extracted=ext_val,
                    document_id=doc.id,
                ))
            else:
                had_subject_mismatch = True
                items.append(_check(
                    category, f"{ad.level}_ocr_subj_{m.subject_name[:20]}",
                    f"{level_label} — {m.subject_name}",
                    "mismatch",
                    f"The marks entered for {m.subject_name} ({ent_val}) do not match the uploaded document ({ext_val}). Please check and correct the information.",
                    entered=ent_val, extracted=ext_val,
                    document_id=doc.id, fix_endpoint="student.academic", fix_anchor=fix_anchor,
                ))

    # 4. Total marks check
    obt, mx, _pct = totals([(m.marks, m.max_marks) for m in ad.marks])
    obt_str = format(obt.normalize(), "f")
    if totals_found:
        if any(_numeric_equal(obt, tf) for tf in totals_found):
            items.append(_check(
                category, f"{ad.level}_ocr_total", f"{level_label} — Total marks",
                "match",
                f"Your {level_label} marksheet total ({obt_str} / {mx}) matches the information entered.",
                entered=obt_str, extracted=obt_str,
                document_id=doc.id,
            ))
        else:
            items.append(_check(
                category, f"{ad.level}_ocr_total", f"{level_label} — Total marks",
                "mismatch",
                f"Entered total marks ({obt_str}) do not match the total detected on the uploaded document ({', '.join(totals_found)}).",
                entered=obt_str, extracted=", ".join(totals_found),
                document_id=doc.id, fix_endpoint="student.academic", fix_anchor=fix_anchor,
            ))
    elif not items and not had_subject_mismatch:
        items.append(_check(
            category, f"{ad.level}_ocr_summary", f"{level_label} — OCR review",
            "pending_review",
            f"Text was extracted from your {level_label.lower()} document, but structured marks could not be automatically matched. It will be verified manually by an administrator.",
            entered=f"{obt_str} / {mx}", extracted="Requires manual review",
            document_id=doc.id, fix_endpoint="student.documents", fix_anchor=f"slot-{ad.level}",
        ))

    if doc.doc_type == "class12_result_webpage":
        items.append(_check(
            category, "class12_webpage_notice", "Class 12 — Result webpage notice",
            "pending_review",
            "A Class 12 result webpage was uploaded instead of an official marksheet. Provisional OCR checks are advisory and require administrator review.",
            entered="Class 12 result webpage", extracted="Pending official verification",
            document_id=doc.id, fix_endpoint="student.documents", fix_anchor="slot-class12",
        ))

    return items


def run_validation(app_row, force_ocr=False, persist=True):
    """
    Validate completeness, cross-field consistency, document integrity, and OCR matches.
    Returns a summary report dictionary with categorized results.
    """
    student = app_row.student
    upload_folder = current_app.config["UPLOAD_FOLDER"]
    checks = []

    # ---- 1. Personal & Family Details ----
    if not app_row.personal_saved:
        checks.append(_check(
            "personal", "personal_saved", "Personal details section",
            "missing",
            "Personal details have not been saved yet.",
            fix_endpoint="student.personal",
        ))
    else:
        checks.append(_check(
            "personal", "student_name", "Student name & identity",
            "match" if student.name else "missing",
            f"Registered student: {student.name} (Aadhaar {mask_aadhaar(student.aadhaar_last4)})."
            if student.name else "Student name is missing.",
            entered=student.name,
            fix_endpoint=None if student.name else "student.personal",
        ))

        parents = {p.relation: p for p in ParentDetail.query.filter_by(application_id=app_row.id).all()}
        fam = app_row.family_situation or "two_parent"
        if fam == "two_parent":
            missing_parents = [rel.capitalize() for rel in ("father", "mother") if rel not in parents or not parents[rel].name]
        elif fam == "single_parent":
            has_one = any(rel in parents and parents[rel].name for rel in ("father", "mother"))
            missing_parents = [] if has_one else ["Father or Mother"]
        else:
            missing_parents = []

        if missing_parents:
            checks.append(_check(
                "personal", "parents_details", "Parent / Guardian details",
                "missing",
                f"Missing required details for: {', '.join(missing_parents)}.",
                fix_endpoint="student.personal",
            ))
        else:
            bad_phones = [
                rel.capitalize() for rel in ("father", "mother")
                if rel in parents and parents[rel].phone and not MOBILE_RE.match(parents[rel].phone)
            ]
            if bad_phones:
                checks.append(_check(
                    "personal", "parents_details", "Parent / Guardian details",
                    "missing",
                    f"Invalid parent phone number for: {', '.join(bad_phones)}.",
                    fix_endpoint="student.personal",
                ))
            else:
                names = [f"{rel.capitalize()} ({parents[rel].name})" for rel in ("father", "mother") if rel in parents and parents[rel].name]
                if app_row.guardian_name:
                    names.append(f"Guardian ({app_row.guardian_name})")
                desc = ", ".join(names) if names else f"Family situation recorded ({fam.replace('_', ' ')})."
                checks.append(_check(
                    "personal", "parents_details", "Parent / Guardian details",
                    "match",
                    f"{desc} — complete.",
                    entered=desc,
                ))

        addrs = {a.kind: a for a in Address.query.filter_by(application_id=app_row.id).all()}
        perm_ok = "permanent" in addrs and PIN_RE.match(addrs["permanent"].pincode or "")
        curr_ok = "current" in addrs and PIN_RE.match(addrs["current"].pincode or "")
        if perm_ok and curr_ok:
            checks.append(_check(
                "personal", "addresses", "Permanent & current addresses",
                "match",
                f"Both addresses saved (PIN {addrs['permanent'].pincode} / {addrs['current'].pincode}).",
                entered=f"{addrs['permanent'].district} ({addrs['permanent'].pincode})",
            ))
        else:
            checks.append(_check(
                "personal", "addresses", "Permanent & current addresses",
                "missing",
                "Permanent and current addresses with valid 6-digit PIN codes are required.",
                fix_endpoint="student.personal",
            ))

        sibs = Sibling.query.filter_by(application_id=app_row.id).all()
        checks.append(_check(
            "personal", "siblings", "Siblings information",
            "match",
            f"{len(sibs)} sibling record(s) included." if sibs else "No siblings added.",
            entered=str(len(sibs)),
        ))

    # ---- 2. Academic Details ----
    c10 = AcademicDetail.query.filter_by(application_id=app_row.id, level="class10").first()
    c12 = AcademicDetail.query.filter_by(application_id=app_row.id, level="class12").first()
    c10_subjects = [(s, services.class10_max_marks()) for s in current_app.config["CLASS10_SUBJECTS"]]

    if not app_row.class10_saved or not c10 or len(c10.marks) < len(c10_subjects):
        checks.append(_check(
            "academic", "class10_details", "Class 10 details & marks",
            "missing",
            "Class 10 school details and all 5 subject marks must be saved.",
            fix_endpoint="student.academic",
        ))
    else:
        obt10, mx10, pct10 = totals([(m.marks, m.max_marks) for m in c10.marks])
        checks.append(_check(
            "academic", "class10_details", "Class 10 details & marks",
            "match",
            f"Class 10 marks saved: {format(obt10.normalize(), 'f')} / {mx10} ({pct10}%) — {c10.board}, {c10.year_of_passing}.",
            entered=f"{format(obt10.normalize(), 'f')}/{mx10}",
        ))

    c12_subjects = []
    if not app_row.class12_saved or not c12 or not c12.group_id:
        checks.append(_check(
            "academic", "class12_details", "Class 12 details & marks",
            "missing",
            "Class 12 school details, group selection, and subject marks must be saved.",
            fix_endpoint="student.academic", fix_anchor="class12",
        ))
    else:
        group = db.session.get(Class12Group, c12.group_id)
        if not group or not group.active or len(c12.marks) != len(group.subjects):
            checks.append(_check(
                "academic", "class12_details", "Class 12 details & marks",
                "missing",
                "Class 12 group subjects are incomplete or inactive. Please review and re-save Class 12.",
                fix_endpoint="student.academic", fix_anchor="class12",
            ))
        else:
            c12_subjects = [(s.subject_name, s.max_marks) for s in group.subjects]
            obt12, mx12, pct12 = totals([(m.marks, m.max_marks) for m in c12.marks])
            checks.append(_check(
                "academic", "class12_details", "Class 12 details & marks",
                "match",
                f"Class 12 ({group.name}) marks saved: {format(obt12.normalize(), 'f')} / {mx12} ({pct12}%) — {c12.board}, {c12.year_of_passing}.",
                entered=f"{format(obt12.normalize(), 'f')}/{mx12}",
            ))

    if c10 and c12:
        if c12.year_of_passing < c10.year_of_passing:
            checks.append(_check(
                "academic", "passing_years", "Class 10 vs Class 12 passing years",
                "missing",
                f"Class 12 passing year ({c12.year_of_passing}) cannot be earlier than Class 10 ({c10.year_of_passing}).",
                entered=f"10th: {c10.year_of_passing}, 12th: {c12.year_of_passing}",
                fix_endpoint="student.academic", fix_anchor="class12",
            ))
        elif c12.year_of_passing - c10.year_of_passing < 2:
            checks.append(_check(
                "academic", "passing_years", "Class 10 vs Class 12 passing years",
                "pending_review",
                f"Class 12 passing year ({c12.year_of_passing}) is less than 2 years after Class 10 ({c10.year_of_passing}). Please confirm this is accurate.",
                entered=f"10th: {c10.year_of_passing}, 12th: {c12.year_of_passing}",
                fix_endpoint="student.academic", fix_anchor="class12",
            ))
        else:
            checks.append(_check(
                "academic", "passing_years", "Class 10 vs Class 12 passing years",
                "match",
                f"Passing years are consistent (Class 10: {c10.year_of_passing}, Class 12: {c12.year_of_passing}).",
                entered=f"10th: {c10.year_of_passing}, 12th: {c12.year_of_passing}",
            ))

    # ---- 3. Documents & Integrity + 4. OCR Document Cross-Checks ----
    doc_map = services.documents_by_slot(app_row)
    ocr_records = {}

    for slot_key, slot in docs.SLOTS.items():
        doc = doc_map.get(slot_key)
        if not doc:
            checks.append(_check(
                "documents", f"doc_{slot_key}", slot["label"],
                "missing",
                f"{slot['label']} has not been uploaded yet.",
                fix_endpoint="student.documents", fix_anchor=f"slot-{slot_key}",
            ))
            continue

        ok, err_msg = _verify_file_on_disk(slot_key, doc, upload_folder)
        if not ok:
            checks.append(_check(
                "documents", f"doc_{slot_key}", slot["label"],
                "missing",
                err_msg,
                document_id=doc.id,
                fix_endpoint="student.documents", fix_anchor=f"slot-{slot_key}",
            ))
            continue

        size_kb = max(1, (doc.size_bytes or 0) // 1024)
        checks.append(_check(
            "documents", f"doc_{slot_key}", slot["label"],
            "match",
            f"Uploaded ({doc.original_name}, {size_kb} KB) and file integrity verified.",
            entered=doc.original_name,
            document_id=doc.id,
        ))

        if slot_key == "photo":
            if doc.quality_note:
                checks.append(_check(
                    "documents", "photo_quality", "Candidate photograph quality",
                    "pending_review",
                    f"{doc.quality_note} (Advisory only — you may upload a clearer photo or proceed.)",
                    document_id=doc.id,
                    fix_endpoint="student.documents", fix_anchor="slot-photo",
                ))
            else:
                checks.append(_check(
                    "documents", "photo_quality", "Candidate photograph quality",
                    "match",
                    "Photograph clarity, size, and brightness look good.",
                    document_id=doc.id,
                ))
            continue

        # Run or load OCR for Aadhaar, Class 10, Class 12
        subj_arg = c10_subjects if slot_key == "class10" else (c12_subjects if slot_key == "class12" else None)
        ocr_row, extracted = _get_or_run_ocr(
            doc, upload_folder, student.name or "", subjects=subj_arg, force_ocr=force_ocr
        )
        ocr_records[slot_key] = ocr_row

        if ocr_row.status != "completed":
            checks.append(_check(
                "ocr", f"ocr_{slot_key}", f"{slot['label']} — OCR read",
                "ocr_failed",
                ocr_row.error or "We could not clearly read your uploaded document. Please upload a clearer document or proceed for manual review.",
                document_id=doc.id,
                fix_endpoint="student.documents", fix_anchor=f"slot-{slot_key}",
            ))
            if slot_key == "class12" and doc.doc_type == "class12_result_webpage":
                checks.append(_check(
                    "ocr", "class12_webpage_notice", "Class 12 — Result webpage notice",
                    "pending_review",
                    "A Class 12 result webpage was uploaded instead of an official marksheet. Provisional OCR checks are advisory and require administrator review.",
                    entered="Class 12 result webpage", extracted="Pending official verification",
                    document_id=doc.id, fix_endpoint="student.documents", fix_anchor="slot-class12",
                ))
            continue

        if slot_key == "aadhaar":
            masked_expected = mask_aadhaar(student.aadhaar_last4)
            cands = extracted.get("aadhaar_last4_candidates") or []
            if cands:
                if student.aadhaar_last4 in cands:
                    checks.append(_check(
                        "ocr", "ocr_aadhaar_number", "Aadhaar document — Aadhaar number",
                        "match",
                        f"Document Aadhaar ending in {student.aadhaar_last4} matches your registered Aadhaar.",
                        entered=masked_expected,
                        extracted=mask_aadhaar(student.aadhaar_last4),
                        document_id=doc.id,
                    ))
                else:
                    checks.append(_check(
                        "ocr", "ocr_aadhaar_number", "Aadhaar document — Aadhaar number",
                        "mismatch",
                        f"Aadhaar digits detected on the document ({', '.join(mask_aadhaar(c) for c in cands)}) do not match your registered Aadhaar ({masked_expected}).",
                        entered=masked_expected,
                        extracted=", ".join(mask_aadhaar(c) for c in cands),
                        document_id=doc.id,
                        fix_endpoint="student.documents", fix_anchor="slot-aadhaar",
                    ))
            else:
                checks.append(_check(
                    "ocr", "ocr_aadhaar_number", "Aadhaar document — Aadhaar number",
                    "pending_review",
                    "Aadhaar digits could not be reliably extracted from the file; an administrator will verify it manually.",
                    entered=masked_expected,
                    extracted="Manual review",
                    document_id=doc.id,
                    fix_endpoint="student.documents", fix_anchor="slot-aadhaar",
                ))

            name_ok = extracted.get("student_name_matched")
            if student.name and name_ok is True:
                checks.append(_check(
                    "ocr", "ocr_aadhaar_name", "Aadhaar document — Student name",
                    "match",
                    "Student name matches the uploaded Aadhaar document.",
                    entered=student.name, extracted=student.name,
                    document_id=doc.id,
                ))
            elif student.name and name_ok is False:
                checks.append(_check(
                    "ocr", "ocr_aadhaar_name", "Aadhaar document — Student name",
                    "mismatch",
                    f"Entered student name ('{student.name}') could not be matched on the Aadhaar document. Please check spelling or upload a clearer copy.",
                    entered=student.name, extracted="Not matched in document",
                    document_id=doc.id,
                    fix_endpoint="student.personal",
                ))

        elif slot_key == "class10" and c10:
            checks.extend(_validate_marksheet_ocr(
                "ocr", "Class 10", doc, c10, extracted, "student.academic", "class10"
            ))
        elif slot_key == "class12" and c12:
            checks.extend(_validate_marksheet_ocr(
                "ocr", "Class 12", doc, c12, extracted, "student.academic", "class12"
            ))

    blocking_count = sum(1 for c in checks if c["status"] in BLOCKING_STATUSES)
    advisory_count = sum(1 for c in checks if c["status"] in ADVISORY_STATUSES)
    match_count = sum(1 for c in checks if c["status"] == "match")
    passed = blocking_count == 0

    if persist:
        ValidationResult.query.filter_by(application_id=app_row.id).delete()
        for c in checks:
            db.session.add(ValidationResult(
                application_id=app_row.id,
                document_id=c["document_id"],
                field_name=c["field_name"],
                entered_value=c["entered_value"],
                extracted_value=c["extracted_value"],
                status=c["status"],
                message=_trunc(c["message"]),
            ))
        if not passed:
            app_row.verification_status = "pending"
        elif advisory_count > 0:
            app_row.verification_status = "needs_review"
        else:
            app_row.verification_status = "ocr_verified"

        db.session.add(AuditLog(
            actor_type="student",
            actor_id=student.id,
            action="validation_run",
            detail=f"passed={passed};match={match_count};advisory={advisory_count};blocking={blocking_count}",
        ))
        db.session.commit()

    return {
        "passed": passed,
        "checks": checks,
        "counts": {
            "total": len(checks),
            "match": match_count,
            "advisory": advisory_count,
            "blocking": blocking_count,
        },
        "ocr_records": ocr_records,
    }


def clear_validation_cache(app_row):
    """Invalidate saved ValidationResult rows when application inputs or documents change."""
    ValidationResult.query.filter_by(application_id=app_row.id).delete()
    if app_row.status == "draft":
        app_row.verification_status = "pending"


def is_validation_passed(app_row) -> bool:
    """Return True if validation has been run on current data with zero blocking errors."""
    if app_row.status != "draft":
        return True
    if not (app_row.personal_saved and app_row.class10_saved and app_row.class12_saved):
        return False
    if not all(services.documents_by_slot(app_row).values()):
        return False
    rows = ValidationResult.query.filter_by(application_id=app_row.id).all()
    if not rows:
        return False
    return not any(r.status in BLOCKING_STATUSES for r in rows)
