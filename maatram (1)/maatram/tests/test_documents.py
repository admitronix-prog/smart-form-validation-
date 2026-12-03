import io
import os
import numpy as np
from PIL import Image, ImageFilter
from maatram.models import db, Application, UploadedDocument
from maatram import services
from .conftest import token, sign_in

rng = np.random.default_rng(1)


def img_bytes(arr, fmt="JPEG"):
    b = io.BytesIO()
    Image.fromarray(arr.astype("uint8")).save(b, fmt)
    return b.getvalue()


def sharp_photo():
    return img_bytes(rng.integers(0, 255, (400, 400)))


def blurry_photo():
    im = Image.fromarray(rng.integers(0, 255, (400, 400)).astype("uint8")).filter(ImageFilter.GaussianBlur(25))
    b = io.BytesIO(); im.save(b, "JPEG"); return b.getvalue()


def dark_photo():
    return img_bytes(rng.integers(0, 30, (400, 400)))


def small_photo():
    return img_bytes(rng.integers(0, 255, (80, 80)))


PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def upload(client, slot, data, name="f.jpg", token_path="/application/documents", **extra):
    t = token(client, token_path)
    form = {"_csrf": t, "file": (io.BytesIO(data), name), **extra}
    return client.post(f"/application/documents/{slot}", data=form,
                       content_type="multipart/form-data", follow_redirects=True)


def files_on_disk(app):
    d = app.config["UPLOAD_FOLDER"]
    if not os.path.isdir(d):
        return []
    out = []
    for root, _dirs, files in os.walk(d):
        for fn in files:
            out.append(os.path.relpath(os.path.join(root, fn), d).replace("\\", "/"))
    return sorted(out)


def test_valid_uploads_and_secure_storage(app, client):
    sign_in(client)
    r = upload(client, "aadhaar", sharp_photo(), "my aadhaar.jpg")
    assert b"Aadhaar card uploaded." in r.data
    upload(client, "class10", PDF, "c10.pdf")
    with app.app_context():
        docs = UploadedDocument.query.all()
        assert {d.doc_type for d in docs} == {"aadhaar", "class10_marksheet"}
        for d in docs:
            assert d.stored_name != d.original_name and len(d.stored_name) > 30
    assert len(files_on_disk(app)) == 2
    assert not os.path.exists(os.path.join(app.static_folder, files_on_disk(app)[0]))
    assert client.get("/static/../uploads/x").status_code == 404


def test_content_checked_not_filename(app, client):
    sign_in(client)
    for data, name in [(b"MZ\x90\x00 pretend exe" * 50, "virus.jpg"),
                       (b"hello text file", "notes.pdf"),
                       (b"\x89PNG\r\n\x1a\n" + b"garbage" * 20, "broken.png"),
                       (b"", "empty.jpg")]:
        r = upload(client, "aadhaar", data, name)
        assert b"Aadhaar card:" in r.data and b"uploaded." not in r.data.replace(b"not uploaded", b"")
    assert files_on_disk(app) == []
    with app.app_context():
        assert UploadedDocument.query.count() == 0


def test_photo_rejects_pdf_and_oversize(app, client):
    sign_in(client)
    r = upload(client, "photo", PDF, "p.pdf")
    assert b"not accepted" in r.data
    big = b"\xff\xd8\xff" + b"0" * (2 * 1024 * 1024 + 10)
    r = upload(client, "photo", big, "big.jpg")
    assert b"too large" in r.data
    assert files_on_disk(app) == []


def test_request_over_limit_gets_friendly_message(app, client):
    sign_in(client)
    r = upload(client, "class10", b"%PDF-" + b"0" * (7 * 1024 * 1024), "huge.pdf")
    assert b"too large" in r.data and r.status_code == 200
    assert files_on_disk(app) == []


def test_replace_deletes_old_file_and_keeps_one_record(app, client):
    sign_in(client)
    upload(client, "class10", PDF, "a.pdf")
    first = files_on_disk(app)
    upload(client, "class10", sharp_photo(), "b.jpg")
    second = files_on_disk(app)
    assert len(second) == 1 and second != first
    with app.app_context():
        assert UploadedDocument.query.count() == 1


def test_class12_accepts_either_type_in_one_slot(app, client):
    sign_in(client)
    upload(client, "class12", PDF, "m.pdf", class12_kind="class12_marksheet")
    upload(client, "class12", sharp_photo(), "w.png", class12_kind="class12_result_webpage")
    with app.app_context():
        rows = UploadedDocument.query.all()
        assert len(rows) == 1 and rows[0].doc_type == "class12_result_webpage"
    r = upload(client, "class12", PDF, "x.pdf", class12_kind="bogus")
    assert b"choose whether" in r.data


def test_photo_quality_is_advisory_not_blocking(app, client):
    sign_in(client)
    r = upload(client, "photo", blurry_photo(), "blur.jpg")
    assert b"blurry" in r.data and b"uploaded." in r.data
    r = upload(client, "photo", dark_photo(), "dark.jpg")
    assert b"too dark" in r.data
    r = upload(client, "photo", small_photo(), "small.jpg")
    assert b"very small" in r.data
    r = upload(client, "photo", sharp_photo(), "ok.jpg")
    assert b"Candidate photograph uploaded." in r.data and b"Note:" not in r.data
    with app.app_context():
        assert UploadedDocument.query.count() == 1  # replaced each time, never rejected


def test_traversal_filename_is_neutralised(app, client):
    sign_in(client)
    upload(client, "aadhaar", sharp_photo(), "../../etc/evil.jpg")
    with app.app_context():
        d = UploadedDocument.query.one()
        assert "/" not in d.original_name and ".." not in d.stored_name
    base = os.path.abspath(app.config["UPLOAD_FOLDER"])
    for rel in files_on_disk(app):
        full = os.path.abspath(os.path.join(base, *rel.split("/")))
        assert os.path.commonpath([base, full]) == base
        assert os.path.dirname(full) != base  # stored inside candidate subfolder


def test_separate_folder_per_candidate(app, client):
    sign_in(client, "9876543210", "234567890123")
    upload(client, "aadhaar", sharp_photo(), "a1.jpg")
    c2 = app.test_client()
    sign_in(c2, "9123456780", "345678901234")
    upload(c2, "aadhaar", sharp_photo(), "a2.jpg")
    stored = files_on_disk(app)
    assert len(stored) == 2
    dirs = {os.path.dirname(p) for p in stored}
    assert dirs == {"candidate_1_9876543210", "candidate_2_9123456780"}


def test_only_owner_can_view_files(app, client):
    sign_in(client)
    upload(client, "aadhaar", sharp_photo(), "a.jpg")
    with app.app_context():
        doc_id = UploadedDocument.query.one().id
    r = client.get(f"/documents/{doc_id}/view")
    assert r.status_code == 200 and r.mimetype == "image/jpeg"
    assert "no-store" in r.headers["Cache-Control"]
    other = app.test_client()
    sign_in(other, "9123456780", "345678901234")
    assert other.get(f"/documents/{doc_id}/view").status_code == 404
    assert app.test_client().get(f"/documents/{doc_id}/view").status_code == 302


def test_unknown_slot_and_unauthenticated(app, client):
    assert client.get("/application/documents").status_code == 302
    sign_in(client)
    t = token(client, "/application/documents")
    assert client.post("/application/documents/nope", data={"_csrf": t}).status_code == 404
    assert client.post("/application/documents/aadhaar", data={}).status_code == 400  # CSRF


def test_progress_requires_all_four_documents(app, client):
    sign_in(client)
    for slot, data, name, extra in [("aadhaar", sharp_photo(), "a.jpg", {}), ("class10", PDF, "c.pdf", {}),
                                    ("class12", PDF, "d.pdf", {"class12_kind": "class12_marksheet"})]:
        upload(client, slot, data, name, **extra)
    with app.app_context():
        a = Application.query.one()
        assert dict(services.progress(a))["Document upload"] is False
    upload(client, "photo", sharp_photo(), "p.jpg")
    with app.app_context():
        a = Application.query.one()
        assert dict(services.progress(a))["Document upload"] is True


def test_locked_after_submission(app, client):
    sign_in(client)
    client.get("/dashboard")
    with app.app_context():
        a = Application.query.one(); a.status = "submitted"; db.session.commit()
    r = upload(client, "aadhaar", sharp_photo(), "a.jpg", token_path="/dashboard")
    assert b"can no longer be edited" in r.data
    assert files_on_disk(app) == []
