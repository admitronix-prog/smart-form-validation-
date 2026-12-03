import os


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "sqlite:///maatram.db")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    AADHAAR_ENC_KEY = os.environ.get("AADHAAR_ENC_KEY", "")
    AADHAAR_HASH_KEY = os.environ.get("AADHAAR_HASH_KEY", "dev-hash-key")
    DEV_SKIP_LOGIN = os.environ.get("DEV_SKIP_LOGIN", "0") == "1"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    UPLOAD_FOLDER = os.path.join(os.path.dirname(os.path.dirname(__file__)), "uploads")
    MAX_CONTENT_LENGTH = 6 * 1024 * 1024

    # Fixed Class 10 subjects (per spec). Max marks live in app_settings.
    CLASS10_SUBJECTS = ["Tamil", "English", "Mathematics", "Science", "Social Science"]
    DEFAULT_SCHOLARSHIP_YEAR = "2027"
    DEFAULT_CLASS10_MAX_MARKS = "100"

    # OCR (Tesseract) and PDF processing
    OCR_ENABLED = os.environ.get("OCR_ENABLED", "1") == "1"
    TESSERACT_CMD = os.environ.get("TESSERACT_CMD", "")
    OCR_LANGUAGES = os.environ.get("OCR_LANGUAGES", "eng+tam")

    # Optional SMS gateway configuration (never claim delivery without a provider)
    SMS_PROVIDER_URL = os.environ.get("SMS_PROVIDER_URL", "")
    SMS_API_KEY = os.environ.get("SMS_API_KEY", "")
    SMS_SENDER_ID = os.environ.get("SMS_SENDER_ID", "MAATRM")
