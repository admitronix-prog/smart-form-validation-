import io
from PIL import Image, ImageDraw
from maatram.models import (
    db, Student, Application, OcrResult, ValidationResult,
    ApplicationStatusHistory, AuditLog, SmsNotification,
)
from maatram import services, ocr
from .conftest import token, sign_in, add_group
from .test_student_flow import PERSONAL, C10, post
from .test_documents import PDF, sharp_photo, upload


def _text_image(lines, size=(900, 500)):
    """Render high-contrast text onto a white PNG image for Tesseract OCR tests."""
    im = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(im)
    y = 30
    for line in lines:
        draw.text((30, y), line, fill="black")
        y += 42
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _complete_student_app(app, client, mobile="9876543210", aadhaar="234567890123",
                          aadhaar_img=None, c10_img=None, c12_img=None, c12_kind="class12_marksheet"):
    sign_in(client, mobile=mobile, aadhaar=aadhaar)
    post(client, "/application/personal", PERSONAL)
    post(client, "/application/academic", C10)
    gid = add_group(app, f"Group-{mobile}", (("Physics", 100), ("Chemistry", 100), ("Maths", 100)))
    c12 = {
        "section": "class12",
        "c12_school_name": "Higher Sec School",
        "c12_school_type": "Government",
        "c12_school_address": "Main Road",
        "c12_board": "State Board",
        "c12_year_of_passing": "2026",
        "c12_group": str(gid),
        "c12_marks_0": "85",
        "c12_marks_1": "90",
        "c12_marks_2": "95",
    }
    post(client, "/application/academic", c12)

    upload(client, "aadhaar", aadhaar_img or sharp_photo(), "aadhaar.png")
    upload(client, "class10", c10_img or PDF, "c10.pdf")
    upload(client, "class12", c12_img or PDF, "c12.pdf", class12_kind=c12_kind)
    upload(client, "photo", sharp_photo(), "photo.jpg")


def test_incomplete_application_blocks_submission(app, client):
    sign_in(client)
    r = client.get("/application/validation")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert "Blocking Issues" in html
    assert "Personal details have not been saved yet" in html

    r_sub = client.get("/application/submit", follow_redirects=True)
    assert b"complete all required sections" in r_sub.data
    with app.app_context():
        a = Application.query.one()
        assert a.status == "draft" and a.application_no is None
        assert dict(services.progress(a))["Validation"] is False


def test_passing_year_consistency_check(app, client):
    _complete_student_app(app, client)
    # Save Class 12 with passing year earlier than Class 10 (2024)
    with app.app_context():
        gid = db.session.query(Application).one().id
    html = client.get("/application/academic").get_data(as_text=True)
    # Grab existing group id from select option
    import re
    m = re.search(r'<option value="(\d+)" selected>', html)
    gid = m.group(1)
    post(client, "/application/academic", {
        "section": "class12",
        "c12_school_name": "Higher Sec School",
        "c12_school_type": "Government",
        "c12_school_address": "Main Road",
        "c12_board": "State Board",
        "c12_year_of_passing": "2022",
        "c12_group": gid,
        "c12_marks_0": "85",
        "c12_marks_1": "90",
        "c12_marks_2": "95",
    })
    r = client.get("/application/validation")
    assert b"cannot be earlier than Class 10" in r.data
    assert client.get("/application/submit").status_code == 302


def test_ocr_validation_matches_and_redacts_aadhaar(app, client):
    aadhaar_img = _text_image([
        "Government of India",
        "Name: Test Student",
        "Aadhaar No: 2345 6789 0123",
    ])
    c10_img = _text_image([
        "Class 10 Marksheet",
        "Name: Test Student",
        "Year: 2024",
        "Tamil 90 100",
        "English 80 100",
        "Mathematics 70 100",
        "Science 60 100",
        "Social Science 50 100",
        "Total: 350",
    ])
    c12_img = _text_image([
        "Class 12 Marksheet",
        "Name: Test Student",
        "Year: 2026",
        "Physics 85 100",
        "Chemistry 90 100",
        "Maths 95 100",
        "Total: 270",
    ])
    _complete_student_app(app, client, aadhaar_img=aadhaar_img, c10_img=c10_img, c12_img=c12_img)
    r = client.get("/application/validation")
    assert r.status_code == 200
    html = r.get_data(as_text=True)

    # Full Aadhaar must NEVER be exposed in OCR raw text, validation rows, or HTML
    assert "234567890123" not in html
    assert "2345 6789 0123" not in html
    with app.app_context():
        for row in OcrResult.query.all():
            assert "234567890123" not in (row.raw_text or "")
            assert "2345 6789 0123" not in (row.raw_text or "")
            assert "234567890123" not in (row.extracted_json or "")
        a = Application.query.one()
        assert dict(services.progress(a))["Validation"] is True


def test_ocr_mismatch_and_revalidation_workflow(app, client):
    c10_img = _text_image([
        "Class 10 Marksheet",
        "Name: Test Student",
        "Year: 2024",
        "Mathematics 88 100",
        "Total: 368",
    ])
    _complete_student_app(app, client, c10_img=c10_img)
    r = client.get("/application/validation")
    html = r.get_data(as_text=True)
    # Entered Mathematics is 70, document has 88 -> mismatch highlighted, not blocked
    assert "Mismatch" in html
    assert "Mathematics" in html
    with app.app_context():
        a = Application.query.one()
        assert a.verification_status == "needs_review"
        assert dict(services.progress(a))["Validation"] is True

    # Fix Class 10 Mathematics mark to 88 -> invalidates validation cache -> re-run clears mismatch
    fixed_c10 = dict(C10, c10_marks_2="88")
    post(client, "/application/academic", fixed_c10)
    with app.app_context():
        assert ValidationResult.query.count() == 0
        assert dict(services.progress(Application.query.one()))["Validation"] is False

    r2 = post(client, "/application/validation", {})
    assert r2.status_code == 302
    html2 = client.get("/application/validation").get_data(as_text=True)
    assert "Marks for Mathematics (88) match the uploaded document" in html2


def test_ocr_failure_and_webpage_advisory_do_not_block_submission(app, client):
    _complete_student_app(app, client, c12_kind="class12_result_webpage")
    r = client.get("/application/validation")
    html = r.get_data(as_text=True)
    assert "A Class 12 result webpage was uploaded" in html
    assert "Pending official verification" in html
    assert "Proceed to Declaration" in html
    # Even with OCR unable to read blank/noise documents, submission remains reachable
    assert client.get("/application/submit").status_code == 200


def test_declaration_required_and_final_submission_generates_unique_ids_and_locks(app, client):
    _complete_student_app(app, client, mobile="9876543210", aadhaar="234567890123")
    client.get("/application/validation")

    # Submitting without declaration checkbox must fail
    r_bad = post(client, "/application/submit", {})
    assert r_bad.status_code == 200
    assert b"You must accept the declaration" in r_bad.data
    with app.app_context():
        a = Application.query.one()
        assert a.status == "draft" and a.application_no is None

    # Submitting with declaration accepted succeeds and locks
    r_ok = post(client, "/application/submit", {"declaration_accepted": "on"})
    assert r_ok.status_code == 302
    assert "/application/receipt" in r_ok.headers["Location"]

    receipt_html = client.get("/application/receipt").get_data(as_text=True)
    assert "MAA-2027-000001" in receipt_html
    assert "234567890123" not in receipt_html

    with app.app_context():
        a = Application.query.one()
        assert a.status == "submitted"
        assert a.declaration_accepted is True
        assert a.application_no == "MAA-2027-000001"
        assert a.submitted_at is not None
        hist = ApplicationStatusHistory.query.filter_by(application_id=a.id).one()
        assert (hist.from_status, hist.to_status) == ("draft", "submitted")
        assert AuditLog.query.filter_by(action="application_submitted", detail="MAA-2027-000001").count() == 1
        sms_row = SmsNotification.query.filter_by(student_id=a.student_id, kind="submission").one()
        assert sms_row.status == "skipped_unverified"

    # Locked against edits after submission
    for path in ("/application/personal", "/application/academic", "/application/documents", "/application/validation"):
        assert client.get(path).status_code == 302
    t = token(client, "/dashboard")
    assert client.post("/application/submit", data={"_csrf": t, "declaration_accepted": "on"}).status_code == 302

    # Second student receives MAA-2027-000002
    c2 = app.test_client()
    _complete_student_app(app, c2, mobile="9123456789", aadhaar="345678901234")
    c2.get("/application/validation")
    r2 = post(c2, "/application/submit", {"declaration_accepted": "on"})
    assert r2.status_code == 302
    with app.app_context():
        s2 = Student.query.filter_by(mobile="9123456789").one()
        assert s2.application.application_no == "MAA-2027-000002"


def test_tesseract_english_and_tamil_language_and_extraction(app):
    with app.app_context():
        cmd = ocr.find_tesseract_cmd()
        assert cmd is not None
        assert ocr._resolve_ocr_lang(cmd) == "eng+tam"

        sample = "\n".join([
            "தமிழ் 94 100",
            "ஆங்கிலம் 89 100",
            "கணிதம் 97 100",
            "அறிவியல் 91 100",
            "சமூக அறிவியல் 93 100",
            "மொத்தம்: 464",
        ])
        fields = ocr.extract_structured_fields(
            "class10_marksheet",
            sample,
            subjects=[("Tamil", 100), ("English", 100), ("Mathematics", 100),
                      ("Science", 100), ("Social Science", 100)],
        )
        assert fields["subjects"] == {
            "Tamil": "94",
            "English": "89",
            "Mathematics": "97",
            "Science": "91",
            "Social Science": "93",
        }
        assert "464" in fields["totals_found"]


def test_extended_fields_cutoff_branding_and_no_db_view_exposed(app, client):
    sign_in(client, mobile="9876543210", aadhaar="234567890123")
    extended_personal = dict(
        PERSONAL,
        dob="2008-05-14",
        email="student@example.com",
        community="BC",
        religion="Hindu",
        first_graduate="Yes",
        referral_source="School teacher",
        family_situation="single_parent",
        mother_name="",
        guardian_name="Uncle Ravi",
        guardian_relation="Uncle",
        maatram_sibling="No",
    )
    r = post(client, "/application/personal", extended_personal)
    assert r.status_code == 302

    post(client, "/application/academic", C10)
    gid = add_group(app, "PCM Group", (("Physics", 100), ("Chemistry", 100), ("Mathematics", 100)))
    post(client, "/application/academic", {
        "section": "class12",
        "c12_school_name": "Higher Sec School",
        "c12_school_type": "Government",
        "c12_school_address": "Main Road",
        "c12_board": "State Board",
        "c12_year_of_passing": "2026",
        "c12_class_teacher_name": "Ms. Priya",
        "c12_class_teacher_phone": "9888877777",
        "c12_group": str(gid),
        "c12_marks_0": "90",
        "c12_marks_1": "80",
        "c12_marks_2": "95",
    })
    upload(client, "aadhaar", sharp_photo(), "aadhaar.jpg")
    upload(client, "class10", PDF, "c10.pdf")
    upload(client, "class12", PDF, "c12.pdf", class12_kind="class12_marksheet")
    upload(client, "photo", sharp_photo(), "photo.jpg")

    client.get("/application/validation")
    r_sub = post(client, "/application/submit", {"declaration_accepted": "on"})
    assert r_sub.status_code == 302

    receipt_html = client.get("/application/receipt").get_data(as_text=True)
    # Engineering cutoff = 95 + 90/2 + 80/2 = 180.0
    assert "180.0 / 200" in receipt_html
    assert "2008-05-14" in receipt_html
    assert "student@example.com" in receipt_html
    assert "Maatram Foundation" in receipt_html
    assert "AdmitVerify" not in receipt_html
    assert "Database Tables" not in receipt_html
    assert client.get("/records").status_code == 404
