import re
import pytest
from maatram import create_app
from maatram.models import db, Class12Group, Class12GroupSubject
from maatram import services


@pytest.fixture
def app(tmp_path):
    app = create_app({"SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path/'t.db'}",
                      "DEV_SKIP_LOGIN": True, "TESTING": True, "SECRET_KEY": "test",
                      "UPLOAD_FOLDER": str(tmp_path / "uploads")})
    with app.app_context():
        db.create_all()
        services.set_setting("scholarship_year", "2027")
        services.set_setting("class10_max_marks", "100")
        db.session.commit()
        yield app


@pytest.fixture
def client(app):
    return app.test_client()


def token(client, path="/"):
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="_csrf" value="([^"]+)"', html).group(1)


def sign_in(client, mobile="9876543210", aadhaar="234567890123"):
    t = token(client, "/")
    return client.post("/", data={"_csrf": t, "mobile": mobile, "aadhaar": aadhaar},
                       follow_redirects=False)


def add_group(app, name="Test Group", subjects=(("Subj A", 100), ("Subj B", 100), ("Subj C", 100))):
    with app.app_context():
        g = Class12Group(name=name)
        for i, (n, m) in enumerate(subjects):
            g.subjects.append(Class12GroupSubject(subject_name=n, max_marks=m, position=i))
        db.session.add(g)
        db.session.commit()
        return g.id
