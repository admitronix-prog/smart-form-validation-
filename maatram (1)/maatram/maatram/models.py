from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import UniqueConstraint, CheckConstraint

db = SQLAlchemy()


def now():
    return datetime.now(timezone.utc)


class AppSetting(db.Model):
    __tablename__ = "app_settings"
    key = db.Column(db.String(64), primary_key=True)
    value = db.Column(db.String(255), nullable=False)


class Student(db.Model):
    __tablename__ = "students"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120))
    dob = db.Column(db.String(20))
    email = db.Column(db.String(160))
    community = db.Column(db.String(60))
    religion = db.Column(db.String(60))
    first_graduate = db.Column(db.String(10))
    referral_source = db.Column(db.String(160))
    mobile = db.Column(db.String(10), unique=True, nullable=False, index=True)
    aadhaar_encrypted = db.Column(db.Text, nullable=False)
    aadhaar_hash = db.Column(db.String(64), unique=True, nullable=False, index=True)
    aadhaar_last4 = db.Column(db.String(4), nullable=False)
    mobile_verified = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class StudentAuthentication(db.Model):
    __tablename__ = "student_authentication"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    otp_hash = db.Column(db.String(128), nullable=False)
    purpose = db.Column(db.String(16), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False)
    attempts = db.Column(db.Integer, default=0, nullable=False)
    consumed = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class Application(db.Model):
    __tablename__ = "applications"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), unique=True, nullable=False)
    application_no = db.Column(db.String(20), unique=True)  # set only on final submission
    scholarship_year = db.Column(db.String(4), nullable=False)
    status = db.Column(db.String(16), default="draft", nullable=False)
    verification_status = db.Column(db.String(20), default="pending", nullable=False)
    family_situation = db.Column(db.String(30))
    guardian_name = db.Column(db.String(120))
    guardian_relation = db.Column(db.String(60))
    maatram_sibling = db.Column(db.String(10))
    personal_saved = db.Column(db.Boolean, default=False, nullable=False)
    class10_saved = db.Column(db.Boolean, default=False, nullable=False)
    class12_saved = db.Column(db.Boolean, default=False, nullable=False)
    declaration_accepted = db.Column(db.Boolean, default=False, nullable=False)
    submitted_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, default=now)
    updated_at = db.Column(db.DateTime, default=now, onupdate=now)
    student = db.relationship("Student", backref=db.backref("application", uselist=False))


class ParentDetail(db.Model):
    __tablename__ = "parent_details"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    relation = db.Column(db.String(8), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(10))
    occupation = db.Column(db.String(120))
    income = db.Column(db.Numeric(12, 2))
    __table_args__ = (UniqueConstraint("application_id", "relation"),)


class Sibling(db.Model):
    __tablename__ = "siblings"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(10))
    role = db.Column(db.String(8), nullable=False)
    school_name = db.Column(db.String(160))
    class_standard = db.Column(db.String(40))
    college_name = db.Column(db.String(160))
    course = db.Column(db.String(120))
    year_of_study = db.Column(db.String(20))
    organization = db.Column(db.String(160))
    designation = db.Column(db.String(120))
    monthly_income = db.Column(db.Numeric(12, 2))


class Address(db.Model):
    __tablename__ = "addresses"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    kind = db.Column(db.String(10), nullable=False)
    door_no = db.Column(db.String(40), nullable=False)
    street = db.Column(db.String(160), nullable=False)
    area = db.Column(db.String(120), nullable=False)
    taluk = db.Column(db.String(80), nullable=False)
    district = db.Column(db.String(80), nullable=False)
    state = db.Column(db.String(80), nullable=False)
    pincode = db.Column(db.String(6), nullable=False)
    same_as_permanent = db.Column(db.Boolean, default=False, nullable=False)
    __table_args__ = (UniqueConstraint("application_id", "kind"),)


class Class12Group(db.Model):
    __tablename__ = "class12_groups"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    subjects = db.relationship("Class12GroupSubject", backref="group",
                               order_by="Class12GroupSubject.position",
                               cascade="all, delete-orphan")


class Class12GroupSubject(db.Model):
    __tablename__ = "class12_group_subjects"
    id = db.Column(db.Integer, primary_key=True)
    group_id = db.Column(db.Integer, db.ForeignKey("class12_groups.id"), nullable=False, index=True)
    subject_name = db.Column(db.String(120), nullable=False)
    max_marks = db.Column(db.Integer, default=100, nullable=False)
    position = db.Column(db.Integer, default=0, nullable=False)
    __table_args__ = (UniqueConstraint("group_id", "subject_name"),)


class AcademicDetail(db.Model):
    __tablename__ = "academic_details"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    level = db.Column(db.String(8), nullable=False)
    school_name = db.Column(db.String(160), nullable=False)
    school_type = db.Column(db.String(20), nullable=False)
    school_address = db.Column(db.String(255), nullable=False)
    board = db.Column(db.String(80), nullable=False)
    year_of_passing = db.Column(db.Integer, nullable=False)
    group_id = db.Column(db.Integer, db.ForeignKey("class12_groups.id"))
    class_teacher_name = db.Column(db.String(120))
    class_teacher_phone = db.Column(db.String(10))
    marks = db.relationship("AcademicSubjectMark", backref="academic", cascade="all, delete-orphan")
    group = db.relationship("Class12Group")
    __table_args__ = (UniqueConstraint("application_id", "level"),)


class AcademicSubjectMark(db.Model):
    __tablename__ = "academic_subject_marks"
    id = db.Column(db.Integer, primary_key=True)
    academic_id = db.Column(db.Integer, db.ForeignKey("academic_details.id"), nullable=False, index=True)
    subject_name = db.Column(db.String(120), nullable=False)
    marks = db.Column(db.Numeric(6, 2), nullable=False)
    max_marks = db.Column(db.Integer, nullable=False)
    __table_args__ = (CheckConstraint("marks >= 0"),)


class UploadedDocument(db.Model):
    __tablename__ = "uploaded_documents"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    doc_type = db.Column(db.String(24), nullable=False)
    original_name = db.Column(db.String(255), nullable=False)
    stored_name = db.Column(db.String(120), nullable=False, unique=True)
    mime_type = db.Column(db.String(60))
    size_bytes = db.Column(db.Integer)
    quality_note = db.Column(db.String(255))
    uploaded_at = db.Column(db.DateTime, default=now)


class OcrResult(db.Model):
    __tablename__ = "ocr_results"
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("uploaded_documents.id"), nullable=False, index=True)
    status = db.Column(db.String(16), nullable=False)
    raw_text = db.Column(db.Text)
    extracted_json = db.Column(db.Text)
    error = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now)


class ValidationResult(db.Model):
    __tablename__ = "validation_results"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    document_id = db.Column(db.Integer, db.ForeignKey("uploaded_documents.id"))
    field_name = db.Column(db.String(60), nullable=False)
    entered_value = db.Column(db.String(255))
    extracted_value = db.Column(db.String(255))
    status = db.Column(db.String(16), nullable=False)
    message = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now)


class AdminUser(db.Model):
    __tablename__ = "admin_users"
    id = db.Column(db.Integer, primary_key=True)
    email = db.Column(db.String(160), unique=True, nullable=False)
    name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(12), nullable=False)
    active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class AdminComment(db.Model):
    __tablename__ = "admin_comments"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    admin_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"), nullable=False)
    comment = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=now)


class ApplicationStatusHistory(db.Model):
    __tablename__ = "application_status_history"
    id = db.Column(db.Integer, primary_key=True)
    application_id = db.Column(db.Integer, db.ForeignKey("applications.id"), nullable=False, index=True)
    from_status = db.Column(db.String(16))
    to_status = db.Column(db.String(16), nullable=False)
    admin_id = db.Column(db.Integer, db.ForeignKey("admin_users.id"))
    created_at = db.Column(db.DateTime, default=now)


class SmsNotification(db.Model):
    __tablename__ = "sms_notifications"
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("students.id"), nullable=False, index=True)
    kind = db.Column(db.String(16), nullable=False)
    status = db.Column(db.String(24), nullable=False)
    provider_ref = db.Column(db.String(80))
    error = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now)


class ApplicationSequence(db.Model):
    __tablename__ = "application_sequences"
    year = db.Column(db.String(4), primary_key=True)
    last_number = db.Column(db.Integer, default=0, nullable=False)


class AuditLog(db.Model):
    __tablename__ = "audit_logs"
    id = db.Column(db.Integer, primary_key=True)
    actor_type = db.Column(db.String(10), nullable=False)
    actor_id = db.Column(db.Integer)
    action = db.Column(db.String(60), nullable=False)
    detail = db.Column(db.String(255))
    created_at = db.Column(db.DateTime, default=now)
