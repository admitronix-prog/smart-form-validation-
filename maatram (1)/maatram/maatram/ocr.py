"""Tesseract OCR and PDF/image text extraction with Aadhaar redaction."""
import json
import os
import re
import shutil
from decimal import Decimal, InvalidOperation
from flask import current_app
from PIL import Image, ImageOps

try:
    import pytesseract
except ImportError:  # pragma: no cover
    pytesseract = None

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    fitz = None


AADHAAR_FULL_RE = re.compile(r"\b([2-9]\d{3})[\s\-]?(\d{4})[\s\-]?(\d{4})\b")
AADHAAR_MASKED_RE = re.compile(r"\b[Xx*]{4}[\s\-]?[Xx*]{4}[\s\-]?(\d{4})\b")
YEAR_RE = re.compile(r"\b(20\d{2})\b")
TOTAL_LINE_RE = re.compile(
    r"(?:grand\s+total|total\s+marks|total\s+obtained|total|மொத்த\s*மதிப்பெண்கள்|மொத்தம்)\s*[:\-]?\s*(\d{2,4}(?:\.\d{1,2})?)",
    re.IGNORECASE,
)

SUBJECT_ALIASES = {
    "tamil": ["tamil", "language i", "lang i", "தமிழ்"],
    "english": ["english", "language ii", "lang ii", "ஆங்கிலம்"],
    "mathematics": ["mathematics", "maths", "math", "கணக்கு", "கணிதம்"],
    "science": ["science", "general science", "அறிவியல்"],
    "social science": ["social science", "social studies", "social", "சமூக அறிவியல்"],
    "physics": ["physics", "phy", "இயற்பியல்"],
    "chemistry": ["chemistry", "che", "chem", "வேதியியல்"],
    "biology": ["biology", "bio", "உயிரியல்"],
    "computer science": ["computer science", "comp sci", "cs", "கணினி அறிவியல்"],
    "accountancy": ["accountancy", "accounts", "கணக்குப்பதிவியல்"],
    "commerce": ["commerce", "வணிகவியல்"],
    "economics": ["economics", "eco", "பொருளியல்"],
}


def find_tesseract_cmd():
    """Return path to the Tesseract binary if available, else None."""
    configured = current_app.config.get("TESSERACT_CMD", "").strip()
    if configured and os.path.isfile(configured):
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


def redact_aadhaar_numbers(text: str) -> str:
    """Replace 12-digit Aadhaar-like numbers with XXXX XXXX <last4> before storing/logging."""
    if not text:
        return ""
    return AADHAAR_FULL_RE.sub(r"XXXX XXXX \3", text)


def _prepare_image_for_ocr(img: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(img)
    w, h = gray.size
    if w < 1000:
        scale = min(3.0, 1200.0 / max(w, 1))
        gray = gray.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    return ImageOps.autocontrast(gray)


def _resolve_ocr_lang(tesseract_cmd: str) -> str | None:
    """Resolve configured OCR languages (default 'eng+tam') against installed Tesseract tessdata."""
    configured = (current_app.config.get("OCR_LANGUAGES") or "eng+tam").strip()
    requested = [part.strip() for part in configured.split("+") if part.strip()]
    if not requested:
        return None
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    try:
        installed = set(pytesseract.get_languages(config=""))
    except Exception:
        return "+".join(requested)
    available = [lang for lang in requested if lang in installed]
    if available:
        return "+".join(available)
    return "eng" if "eng" in installed else None


def _ocr_image(img: Image.Image, tesseract_cmd: str) -> str:
    if pytesseract is None or not tesseract_cmd:
        raise RuntimeError("Tesseract OCR is not available on this server.")
    pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
    prepared = _prepare_image_for_ocr(img)
    lang = _resolve_ocr_lang(tesseract_cmd)
    kwargs = {"lang": lang} if lang else {}
    return pytesseract.image_to_string(prepared, **kwargs) or ""


def extract_text_from_file(path: str, mime_type: str | None = None) -> tuple[str, str]:
    """
    Extract text from an image or PDF file.
    Returns (text, method) where method is 'pdf_text', 'ocr_pdf', or 'ocr_image'.
    Raises RuntimeError if extraction cannot run or file is unreadable.
    """
    if not os.path.isfile(path):
        raise RuntimeError("Uploaded document file is missing from storage.")

    is_pdf = (mime_type == "application/pdf") or path.lower().endswith(".pdf")
    if is_pdf:
        if fitz is None:
            raise RuntimeError("PDF processing library is not installed.")
        doc = fitz.open(path)
        try:
            embedded_parts = [page.get_text("text") or "" for page in doc[:5]]
            embedded = "\n".join(embedded_parts).strip()
            if len(embedded) >= 30:
                return embedded, "pdf_text"

            tesseract_cmd = find_tesseract_cmd()
            if not tesseract_cmd:
                if embedded:
                    return embedded, "pdf_text"
                raise RuntimeError("Tesseract OCR is not available to read scanned PDFs.")

            ocr_parts = []
            for page in doc[:3]:
                pix = page.get_pixmap(dpi=220)
                mode = "RGBA" if pix.alpha else "RGB"
                img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
                ocr_parts.append(_ocr_image(img, tesseract_cmd))
            return "\n".join(ocr_parts).strip(), "ocr_pdf"
        finally:
            doc.close()

    tesseract_cmd = find_tesseract_cmd()
    if not tesseract_cmd:
        raise RuntimeError("Tesseract OCR is not available on this server.")
    with Image.open(path) as img:
        return _ocr_image(img, tesseract_cmd).strip(), "ocr_image"


def _normalize(text: str) -> str:
    # Keep ASCII alphanumerics and Tamil Unicode block (\u0B80-\u0BFF)
    return re.sub(r"[^a-z0-9\u0b80-\u0bff\s]", " ", (text or "").lower()).strip()


def _alias_in_line(alias: str, norm_line: str) -> bool:
    norm_alias = _normalize(alias)
    if not norm_alias:
        return False
    if norm_alias.isascii():
        return bool(re.search(rf"\b{re.escape(norm_alias)}\b", norm_line))
    return norm_alias in norm_line


def name_matches_text(name: str, raw_text: str) -> bool | None:
    """Return True if significant tokens of name appear in raw_text, False if clearly not, None if inconclusive."""
    tokens = [t for t in _normalize(name).split() if len(t) >= 2]
    if not tokens or not raw_text:
        return None
    norm_text = f" {_normalize(raw_text)} "
    matched = sum(1 for t in tokens if f" {t} " in norm_text)
    if len(tokens) == 1:
        return matched == 1
    return matched >= max(1, (len(tokens) + 1) // 2)


def extract_structured_fields(doc_type: str, raw_text: str, student_name: str = "",
                              subjects: list[tuple[str, int]] | None = None) -> dict:
    """Parse structured fields from OCR text according to document type."""
    redacted = redact_aadhaar_numbers(raw_text)
    info = {
        "char_count": len(redacted.strip()),
        "student_name_matched": name_matches_text(student_name, redacted) if student_name else None,
        "years": sorted(set(YEAR_RE.findall(redacted))),
    }

    if doc_type == "aadhaar":
        last4_set = []
        for m in AADHAAR_FULL_RE.finditer(raw_text or ""):
            if m.group(3) not in last4_set:
                last4_set.append(m.group(3))
        for m in AADHAAR_MASKED_RE.finditer(raw_text or ""):
            if m.group(1) not in last4_set:
                last4_set.append(m.group(1))
        info["aadhaar_last4_candidates"] = last4_set
        return info

    # Marksheet or result webpage
    totals_found = []
    for m in TOTAL_LINE_RE.finditer(redacted):
        try:
            totals_found.append(str(Decimal(m.group(1))))
        except InvalidOperation:
            pass
    info["totals_found"] = totals_found

    extracted_subjects = {}
    lines = [ln.strip() for ln in redacted.splitlines() if ln.strip()]
    for subj_name, max_marks in (subjects or []):
        key_lower = subj_name.lower().strip()
        aliases = SUBJECT_ALIASES.get(key_lower, [key_lower])
        for line in lines:
            line_low = _normalize(line)
            if any(_alias_in_line(a, line_low) for a in aliases):
                nums = re.findall(r"\b(\d{1,3}(?:\.\d{1,2})?)\b", line)
                # Pick plausible mark numbers <= max_marks (preferring the last valid mark or first non-max score)
                valid_nums = []
                for n in nums:
                    try:
                        val = Decimal(n)
                        if Decimal(0) <= val <= Decimal(max_marks):
                            valid_nums.append(val)
                    except InvalidOperation:
                        pass
                if valid_nums:
                    # If line contains both obtained and max_marks (e.g. "Mathematics 92 100"), pick obtained before max
                    non_max = [v for v in valid_nums if v != Decimal(max_marks)]
                    chosen = non_max[-1] if non_max else valid_nums[-1]
                    extracted_subjects[subj_name] = format(chosen.normalize(), "f")
                    break
    info["subjects"] = extracted_subjects
    return info


def process_document_ocr(doc, upload_folder: str, student_name: str = "",
                         subjects: list[tuple[str, int]] | None = None) -> dict:
    """
    Run OCR/text extraction on an UploadedDocument.
    Returns dict with keys: status ('completed' | 'failed'), raw_text, extracted (dict), error (str|None), method.
    """
    if not current_app.config.get("OCR_ENABLED", True):
        return {
            "status": "failed",
            "raw_text": "",
            "extracted": {},
            "error": "Automated OCR is currently disabled. Manual review will be used.",
            "method": "disabled",
        }

    from . import documents as docs
    try:
        path = docs.resolve_stored_path(upload_folder, doc.stored_name)
    except docs.UploadError as exc:
        return {
            "status": "failed",
            "raw_text": "",
            "extracted": {},
            "error": str(exc)[:255],
            "method": "error",
        }
    try:
        raw_text, method = extract_text_from_file(path, doc.mime_type)
    except Exception as exc:
        return {
            "status": "failed",
            "raw_text": "",
            "extracted": {},
            "error": str(exc)[:255],
            "method": "error",
        }

    redacted = redact_aadhaar_numbers(raw_text)
    if len(redacted.strip()) < 12:
        return {
            "status": "failed",
            "raw_text": redacted,
            "extracted": {"char_count": len(redacted.strip()), "method": method},
            "error": "We could not clearly read your uploaded document. Please upload a clearer document.",
            "method": method,
        }

    extracted = extract_structured_fields(doc.doc_type, raw_text, student_name=student_name, subjects=subjects)
    extracted["method"] = method
    return {
        "status": "completed",
        "raw_text": redacted[:8000],
        "extracted": extracted,
        "error": None,
        "method": method,
    }


def serialize_extracted(extracted: dict) -> str:
    return json.dumps(extracted or {}, ensure_ascii=False)
