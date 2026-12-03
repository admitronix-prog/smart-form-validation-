"""Upload validation, secure storage and photo quality heuristics."""
import os
import secrets
import numpy as np
from PIL import Image, UnidentifiedImageError

Image.MAX_IMAGE_PIXELS = 40_000_000  # guards against decompression bombs

MB = 1024 * 1024

# slot key -> definition. Class 12 is one slot that accepts either a marksheet or a result webpage.
SLOTS = {
    "aadhaar": dict(label="Aadhaar card", types=["aadhaar"], formats={"jpg", "png", "pdf"}, max=5 * MB),
    "class10": dict(label="Class 10 marksheet", types=["class10_marksheet"], formats={"jpg", "png", "pdf"}, max=5 * MB),
    "class12": dict(label="Class 12 marksheet or result webpage",
                    types=["class12_marksheet", "class12_result_webpage"],
                    formats={"jpg", "png", "pdf"}, max=5 * MB),
    "photo": dict(label="Candidate photograph", types=["photo"], formats={"jpg", "png"}, max=2 * MB),
}
CLASS12_CHOICES = {"class12_marksheet": "Class 12 marksheet", "class12_result_webpage": "Class 12 result webpage"}


class UploadError(Exception):
    pass


def sniff_format(head: bytes):
    """Decide the real type from file content, not from the filename or browser-sent MIME type."""
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"%PDF-"):
        return "pdf"
    return None


MIME = {"jpg": "image/jpeg", "png": "image/png", "pdf": "application/pdf"}


def validate_upload(slot_key, data: bytes):
    """Return the detected format or raise UploadError with a message safe to show the student."""
    slot = SLOTS[slot_key]
    if not data:
        raise UploadError("The file is empty. Please choose a file.")
    if len(data) > slot["max"]:
        raise UploadError(f"The file is too large. The limit is {slot['max'] // MB} MB.")
    fmt = sniff_format(data[:16])
    if fmt is None or fmt not in slot["formats"]:
        allowed = ", ".join(sorted(f.upper() for f in slot["formats"]))
        raise UploadError(f"This file type is not accepted here. Upload one of: {allowed}.")
    if fmt in ("jpg", "png"):
        try:
            import io
            with Image.open(io.BytesIO(data)) as im:
                im.verify()
        except (UnidentifiedImageError, Exception):
            raise UploadError("This image could not be opened. It may be damaged. Please upload it again.")
    return fmt


def candidate_subdir(student) -> str:
    """Return a clean, traversal-safe directory name dedicated to one candidate."""
    digits = "".join(ch for ch in (student.mobile or "") if ch.isdigit()) or "unknown"
    return f"candidate_{student.id}_{digits}"


def resolve_stored_path(folder: str, stored_name: str) -> str:
    """Resolve a stored relative path within `folder`, blocking any directory traversal."""
    base = os.path.abspath(folder)
    clean_rel = (stored_name or "").replace("\\", "/").lstrip("/")
    target = os.path.abspath(os.path.join(base, *clean_rel.split("/")))
    if os.path.commonpath([base, target]) != base:
        raise UploadError("Invalid stored document path.")
    return target


def store_file(folder, data: bytes, fmt: str, subdir: str | None = None):
    """Write under a random name inside the candidate's folder. Returns relative stored path."""
    target_dir = folder
    rel_prefix = ""
    if subdir:
        safe_sub = os.path.basename(subdir.strip("/\\"))
        if safe_sub:
            target_dir = os.path.join(folder, safe_sub)
            rel_prefix = f"{safe_sub}/"
    os.makedirs(target_dir, exist_ok=True)
    name = f"{secrets.token_hex(16)}.{fmt}"
    with open(os.path.join(target_dir, name), "wb") as fh:
        fh.write(data)
    return f"{rel_prefix}{name}"


def delete_file(folder, stored_name):
    try:
        path = resolve_stored_path(folder, stored_name)
    except UploadError:
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        pass


# ---- photograph quality: advisory only, never blocks the upload ----
BLUR_THRESHOLD = 40.0        # variance of Laplacian; heuristic, tune with real photos
DARK_THRESHOLD = 60          # mean brightness 0-255
BRIGHT_THRESHOLD = 215
MIN_SIDE = 200               # pixels


def photo_quality_notes(data: bytes):
    """Return a list of plain-language issues. Empty list means no problems detected."""
    import io
    notes = []
    with Image.open(io.BytesIO(data)) as im:
        im = im.convert("L")
        w, h = im.size
        if min(w, h) < MIN_SIDE:
            notes.append("The photograph is very small. Upload a larger one if you can.")
        im.thumbnail((800, 800))
        a = np.asarray(im, dtype=np.float32)
    mean = float(a.mean())
    if mean < DARK_THRESHOLD:
        notes.append("The photograph looks too dark. Try one taken in better light.")
    elif mean > BRIGHT_THRESHOLD:
        notes.append("The photograph looks too bright or washed out. Try one with softer light.")
    if a.std() < 12:
        notes.append("The photograph has very little detail and may be hard to see.")
    if a.shape[0] > 2 and a.shape[1] > 2:
        lap = (-4 * a[1:-1, 1:-1] + a[:-2, 1:-1] + a[2:, 1:-1] + a[1:-1, :-2] + a[1:-1, 2:])
        if float(lap.var()) < BLUR_THRESHOLD:
            notes.append("The photograph looks blurry. Please upload a clearer one.")
    return notes
