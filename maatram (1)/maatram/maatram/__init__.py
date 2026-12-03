import click
from flask import Flask, flash, redirect, url_for
from sqlalchemy import inspect, text
from .config import Config
from .models import db, Class12Group, Class12GroupSubject, ApplicationSequence
from .security import csrf_token, check_csrf
from . import services


def _ensure_columns():
    """Safely add new relational columns to an existing SQLite/SQL DB if missing."""
    inspector = inspect(db.engine)
    existing_tables = set(inspector.get_table_names())
    additions = {
        "students": [
            ("dob", "VARCHAR(20)"),
            ("email", "VARCHAR(160)"),
            ("community", "VARCHAR(60)"),
            ("religion", "VARCHAR(60)"),
            ("first_graduate", "VARCHAR(10)"),
            ("referral_source", "VARCHAR(160)"),
        ],
        "applications": [
            ("family_situation", "VARCHAR(30)"),
            ("guardian_name", "VARCHAR(120)"),
            ("guardian_relation", "VARCHAR(60)"),
            ("maatram_sibling", "VARCHAR(10)"),
        ],
        "academic_details": [
            ("class_teacher_name", "VARCHAR(120)"),
            ("class_teacher_phone", "VARCHAR(10)"),
        ],
    }
    for table, cols in additions.items():
        if table not in existing_tables:
            continue
        present = {c["name"] for c in inspector.get_columns(table)}
        for col_name, col_type in cols:
            if col_name not in present:
                db.session.execute(text(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_type}"))
    db.session.commit()


def create_app(overrides=None):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if overrides:
        app.config.update(overrides)
    db.init_app(app)

    app.before_request(check_csrf)
    app.jinja_env.globals["csrf_token"] = csrf_token

    from .routes_student import bp as student_bp
    app.register_blueprint(student_bp)

    @app.errorhandler(413)
    def too_large(_e):
        flash("That file is too large. Photographs can be up to 2 MB and other documents up to 5 MB.", "error")
        return redirect(url_for("student.documents"))

    @app.after_request
    def security_headers(resp):
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:")
        return resp

    with app.app_context():
        _ensure_columns()

    @app.cli.command("init-db")
    def init_db():
        """Create tables and default settings."""
        db.create_all()
        _ensure_columns()
        if not services.get_setting("scholarship_year"):
            services.set_setting("scholarship_year", app.config["DEFAULT_SCHOLARSHIP_YEAR"])
        if not services.get_setting("class10_max_marks"):
            services.set_setting("class10_max_marks", app.config["DEFAULT_CLASS10_MAX_MARKS"])
        year = services.get_setting("scholarship_year", app.config["DEFAULT_SCHOLARSHIP_YEAR"])
        if not db.session.get(ApplicationSequence, year):
            db.session.add(ApplicationSequence(year=year, last_number=0))
        db.session.commit()
        click.echo("Database ready.")

    @app.cli.command("add-class12-group")
    @click.argument("name")
    @click.argument("subjects")
    def add_group(name, subjects):
        """SUBJECTS format: 'Tamil:100,English:100'. Temporary helper until the admin screen exists."""
        g = Class12Group(name=name)
        for i, part in enumerate(subjects.split(",")):
            sub, _, mx = part.partition(":")
            g.subjects.append(Class12GroupSubject(subject_name=sub.strip(),
                                                  max_marks=int(mx or 100), position=i))
        db.session.add(g)
        db.session.commit()
        click.echo(f"Added group {name}.")

    return app
