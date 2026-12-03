from decimal import Decimal
from maatram.models import (db, Student, Application, ParentDetail, Sibling, Address,
                            AcademicDetail, AcademicSubjectMark)
from maatram.validators import totals, valid_aadhaar
from .conftest import token, sign_in, add_group

PERSONAL = {
    "student_name": "Test Student",
    "father_name": "Test Father", "father_phone": "9000000001", "father_occupation": "Farmer", "father_income": "120000",
    "mother_name": "Test Mother", "mother_phone": "", "mother_occupation": "Homemaker", "mother_income": "",
    "perm_door_no": "12", "perm_street": "Main St", "perm_area": "Area", "perm_taluk": "Taluk",
    "perm_district": "Dist", "perm_state": "TN", "perm_pincode": "636001",
    "same_as_permanent": "on",
}
C10 = {"section": "class10", "c10_school_name": "School X", "c10_school_type": "Government",
       "c10_school_address": "Addr", "c10_board": "State Board", "c10_year_of_passing": "2024",
       **{f"c10_marks_{i}": v for i, v in enumerate(["90", "80", "70", "60", "50"])}}


def post(client, path, data):
    data = dict(data, _csrf=token(client, path))
    return client.post(path, data=data)


def test_entry_disabled_without_flag(app):
    app.config["DEV_SKIP_LOGIN"] = False
    r = app.test_client().get("/")
    assert r.status_code == 503


def test_aadhaar_format_check():
    assert valid_aadhaar("234567890123")
    assert not valid_aadhaar("123456789012") and not valid_aadhaar("2345")


def test_registration_stores_aadhaar_encrypted_and_masked(app, client):
    r = sign_in(client)
    assert r.status_code == 302
    with app.app_context():
        s = Student.query.one()
        assert "234567890123" not in s.aadhaar_encrypted and "234567890123" not in s.aadhaar_hash
        assert s.aadhaar_last4 == "0123"
    html = client.get("/dashboard").get_data(as_text=True)
    assert "XXXX XXXX 0123" in html and "234567890123" not in html


def test_duplicate_aadhaar_blocked_and_existing_mobile_resumes(app, client):
    sign_in(client)
    c2 = app.test_client()
    t = token(c2)
    r = c2.post("/", data={"_csrf": t, "mobile": "9111111111", "aadhaar": "234567890123"})
    assert b"already registered" in r.data
    with app.app_context():
        assert Student.query.count() == 1
    c3 = app.test_client()
    r = c3.post("/", data={"_csrf": token(c3), "mobile": "9876543210", "aadhaar": ""})
    assert r.status_code == 302  # existing mobile continues the same application


def test_csrf_required(client):
    sign_in(client)
    r = client.post("/application/personal", data=PERSONAL)
    assert r.status_code == 400


def test_pages_require_session(client):
    assert client.get("/application/personal").status_code == 302


def test_personal_save_and_draft_recovery_with_multiple_siblings(app, client):
    sign_in(client)
    data = dict(PERSONAL)
    data = {k: [v] for k, v in data.items()}
    data.update({
        "sib_name": ["Sch Kid", "Col Kid", "Job Sib"],
        "sib_phone": ["", "9222222222", ""],
        "sib_role": ["school", "college", "job"],
        "sib_school_name": ["S1", "", ""], "sib_class_standard": ["8", "", ""],
        "sib_college_name": ["", "C1", ""], "sib_course": ["", "BSc", ""], "sib_year_of_study": ["", "2", ""],
        "sib_organization": ["", "", "Org"], "sib_designation": ["", "", "Clerk"], "sib_monthly_income": ["", "", "15000"],
    })
    r = post(client, "/application/personal", data)
    assert r.status_code == 302, r.get_data(as_text=True)[:500]
    with app.app_context():
        sibs = Sibling.query.order_by(Sibling.id).all()
        assert [s.role for s in sibs] == ["school", "college", "job"]
        assert sibs[0].school_name == "S1" and sibs[1].course == "BSc"
        assert sibs[2].monthly_income == Decimal("15000")
        addrs = {a.kind: a for a in Address.query.all()}
        assert addrs["current"].street == "Main St" and addrs["current"].same_as_permanent
        assert Application.query.one().personal_saved is True
    # "close the browser": fresh client signs in with the same mobile and sees saved data
    c2 = app.test_client()
    c2.post("/", data={"_csrf": token(c2), "mobile": "9876543210", "aadhaar": ""})
    html = c2.get("/application/personal").get_data(as_text=True)
    for v in ("Test Student", "Test Father", "Col Kid", "Job Sib", "636001"):
        assert v in html


def test_personal_validation_errors_server_side(app, client):
    sign_in(client)
    bad = dict(PERSONAL, student_name="", father_phone="123", perm_pincode="12", father_income="-5")
    r = post(client, "/application/personal", bad)
    html = r.get_data(as_text=True)
    assert r.status_code == 200
    assert "Student name is required." in html and "valid 10-digit" in html
    assert "valid 6-digit PIN" in html and "0 or more" in html
    with app.app_context():
        assert Application.query.one().personal_saved is False
        assert ParentDetail.query.count() == 0


def test_sibling_requires_role_fields(app, client):
    sign_in(client)
    data = {k: [v] for k, v in PERSONAL.items()}
    data.update({"sib_name": ["A"], "sib_phone": [""], "sib_role": ["job"], "sib_organization": [""],
                 "sib_designation": [""], "sib_monthly_income": [""]})
    r = post(client, "/application/personal", data)
    assert r.status_code == 200
    with app.app_context():
        assert Sibling.query.count() == 0


def test_class10_saves_and_totals(app, client):
    sign_in(client)
    r = post(client, "/application/academic", C10)
    assert r.status_code == 302
    with app.app_context():
        ad = AcademicDetail.query.filter_by(level="class10").one()
        assert [m.subject_name for m in ad.marks] == ["Tamil", "English", "Mathematics", "Science", "Social Science"]
        obt, mx, pct = totals([(m.marks, m.max_marks) for m in ad.marks])
        assert (obt, mx, pct) == (Decimal(350), Decimal(500), Decimal("70.00"))
        assert Application.query.one().class10_saved is True


def test_class10_marks_over_max_rejected(app, client):
    sign_in(client)
    r = post(client, "/application/academic", dict(C10, c10_marks_2="101"))
    assert r.status_code == 200 and b"cannot exceed 100" in r.data
    with app.app_context():
        assert AcademicDetail.query.count() == 0


def test_class10_and_class12_are_separate_records(app, client):
    gid = add_group(app)
    sign_in(client)
    post(client, "/application/academic", C10)
    c12 = {"section": "class12", "c12_school_name": "School Y", "c12_school_type": "Private",
           "c12_school_address": "Addr2", "c12_board": "State Board", "c12_year_of_passing": "2026",
           "c12_group": str(gid), "c12_marks_0": "80", "c12_marks_1": "90", "c12_marks_2": "70"}
    r = post(client, "/application/academic", c12)
    assert r.status_code == 302
    with app.app_context():
        rows = {a.level: a for a in AcademicDetail.query.all()}
        assert set(rows) == {"class10", "class12"}
        assert [m.subject_name for m in rows["class12"].marks] == ["Subj A", "Subj B", "Subj C"]
        assert rows["class12"].group_id == gid and rows["class10"].group_id is None
        assert rows["class10"].school_name == "School X" and rows["class12"].school_name == "School Y"


def test_class12_subjects_follow_group_and_reject_without_group(app, client):
    g1 = add_group(app, "G1", (("P", 100), ("Q", 100)))
    sign_in(client)
    base = {"section": "class12", "c12_school_name": "Y", "c12_school_type": "Private",
            "c12_school_address": "A", "c12_board": "B", "c12_year_of_passing": "2026"}
    r = post(client, "/application/academic", dict(base, c12_marks_0="1", c12_marks_1="2"))
    assert b"Choose your Class 12 group" in r.data
    # marks above that group's configured maximum are rejected
    r = post(client, "/application/academic", dict(base, c12_group=str(g1), c12_marks_0="101", c12_marks_1="2"))
    assert b"cannot exceed 100" in r.data
    # a third mark is ignored because G1 has only two subjects
    r = post(client, "/application/academic", dict(base, c12_group=str(g1), c12_marks_0="50", c12_marks_1="60", c12_marks_2="99"))
    assert r.status_code == 302
    with app.app_context():
        assert AcademicSubjectMark.query.count() == 2


def test_no_groups_configured_message_and_group_is_after_school_fields(app, client):
    sign_in(client)
    html = client.get("/application/academic").get_data(as_text=True)
    assert "not been configured" in html
    # group subsection comes after the other Class 12 school fields (spec: last subsection)
    app2 = app
    add_group(app2)
    html = client.get("/application/academic").get_data(as_text=True)
    assert html.index('id="c12_year_of_passing"') < html.index('id="c12_group"')


def test_academic_draft_recovery(app, client):
    gid = add_group(app)
    sign_in(client)
    post(client, "/application/academic", C10)
    c2 = app.test_client()
    c2.post("/", data={"_csrf": token(c2), "mobile": "9876543210", "aadhaar": ""})
    html = c2.get("/application/academic").get_data(as_text=True)
    assert 'value="School X"' in html and 'value="90"' in html


def test_locked_after_submission(app, client):
    sign_in(client)
    with app.app_context():
        a = Application.query.first() or None
    client.get("/dashboard")
    with app.app_context():
        a = Application.query.one()
        a.status = "submitted"
        db.session.commit()
    assert client.get("/application/personal").status_code == 302
    r = post(client, "/dashboard", {}) if False else None
    t = token(client, "/dashboard")
    assert client.post("/application/academic", data=dict(C10, _csrf=t)).status_code == 302
    with app.app_context():
        assert AcademicDetail.query.count() == 0
