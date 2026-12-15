import io
import json
import os
import re
import sqlite3
import uuid
from itertools import chain
from pathlib import Path
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)

import db
from filler import derived_names, fill_docx, fill_pdf
from tags import extract_tags

BASE = Path(__file__).parent
DATA_DIR = BASE / "instance"
TEMPLATE_DIR = DATA_DIR / "templates"
DB_PATH = DATA_DIR / "contracts.db"
RECORDS_PER_PAGE = 25
TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY", "dev-only-change-me")
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024
db.init_db(DB_PATH)


def get_db():
    if "db" not in g:
        g.db = db.connect(DB_PATH)
    return g.db


@app.teardown_appcontext
def close_db(_):
    conn = g.pop("db", None)
    if conn:
        conn.close()


@app.context_processor
def nav():
    # Once something has been generated, the "Generate" tab returns to that exact page.
    return {"back": request.full_path.rstrip("?"),
            "generate_url": session.get("last_gen") or url_for("generate_page"),
            "has_generated": bool(session.get("last_gen"))}


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "contract"


def safe_back(default):
    back = request.form.get("back", "")
    return back if back.startswith("/") and not back.startswith("//") else default


def list_templates(conn):
    return [dict(r, tags=json.loads(r["tags"]))
            for r in conn.execute("SELECT * FROM templates ORDER BY name COLLATE NOCASE")]


# ---------- pages ----------
def generate_context():
    """State for the Generate page."""
    conn = get_db()
    datasets, templates = db.list_datasets(conn), list_templates(conn)
    ds_id, tpl_id = request.args.get("dataset", type=int), request.args.get("template", type=int)
    q = request.args.get("q", "").strip()
    ds = next((d for d in datasets if d["id"] == ds_id), None)
    tpl = next((t for t in templates if t["id"] == tpl_id), None)
    ctx = dict(datasets=datasets, templates=templates, ds=ds, tpl=tpl, q=q,
               results=[], missing=[], unused=[], mapping={}, columns=[])
    if ds and tpl:
        total = db.count_records(conn, ds_id, q)
        page_count = max(1, (total + RECORDS_PER_PAGE - 1) // RECORDS_PER_PAGE)
        page = min(max(request.args.get("page", 1, type=int), 1), page_count)
        session["last_gen"] = url_for("generate_page", dataset=ds_id, template=tpl_id, q=q, page=page)
        columns, tags = ds["columns"], tpl["tags"]
        mapping = json.loads(tpl["mapping"])
        derived = derived_names(columns)
        used = {mapping.get(t, t) for t in tags}
        ctx.update(columns=columns, mapping=mapping,
                   missing=[t for t in tags if mapping.get(t, t) not in set(columns) | derived],
                   unused=[c for c in columns if c not in used and c not in derived],
                   total=total, page=page, page_count=page_count,
                   results=db.search_records(conn, ds_id, q, RECORDS_PER_PAGE, (page - 1) * RECORDS_PER_PAGE))
    return ctx


@app.route("/")
def home():
    return render_template("home.html")


@app.route("/about")
def about():
    return redirect(url_for("home"))


# ---------- datasets ----------
@app.route("/datasets")
def datasets_page():
    return render_template("datasets.html", datasets=db.list_datasets(get_db()))


@app.post("/datasets/upload")
def upload_dataset():
    f = request.files.get("file")
    name = request.form.get("name", "").strip()
    if not f or not f.filename.lower().endswith(".csv"):
        flash("Please choose a .csv file.", "error")
        return redirect(safe_back(url_for("datasets_page")))
    name = name or Path(f.filename).stem
    try:
        _, n = db.import_dataset(get_db(), name, f.read(), request.form.get("key_column", "").strip() or None)
        flash(f"Loaded {n} records into '{name}'.", "ok")
    except (ValueError, UnicodeDecodeError) as e:
        flash(f"Could not load CSV: {e}", "error")
    return redirect(safe_back(url_for("datasets_page")))


@app.post("/datasets/<int:ds_id>/rename")
def rename_dataset(ds_id):
    name = request.form.get("name", "").strip()
    if not name:
        flash("Name can't be empty.", "error")
    else:
        try:
            db.rename_dataset(get_db(), ds_id, name)
            flash(f"Renamed to '{name}'.", "ok")
        except sqlite3.IntegrityError:
            flash(f"A dataset called '{name}' already exists.", "error")
    return redirect(safe_back(url_for("datasets_page")))


@app.post("/datasets/<int:ds_id>/delete")
def delete_dataset(ds_id):
    db.delete_dataset(get_db(), ds_id)
    session.pop("last_gen", None)
    flash("Dataset deleted.", "ok")
    return redirect(safe_back(url_for("datasets_page")))


# ---------- templates ----------
@app.route("/templates")
def templates_page():
    return render_template("templates_page.html", templates=list_templates(get_db()))


@app.post("/templates/upload")
def upload_template():
    f = request.files.get("file")
    ext = Path(f.filename).suffix.lower().lstrip(".") if f and f.filename else ""
    if ext not in ("docx", "pdf"):
        flash("Templates must be .docx or .pdf.", "error")
        return redirect(safe_back(url_for("templates_page")))
    name = request.form.get("name", "").strip() or Path(f.filename).stem
    path = TEMPLATE_DIR / f"{uuid.uuid4().hex}.{ext}"
    f.save(path)
    try:
        tags = extract_tags(path, ext)
    except Exception as e:  # corrupt or password-protected file
        path.unlink(missing_ok=True)
        flash(f"Could not read the template: {e}", "error")
        return redirect(safe_back(url_for("templates_page")))
    if not tags:
        path.unlink(missing_ok=True)
        flash("No tags found in that file. Check the tag syntax in tags.py.", "error")
        return redirect(safe_back(url_for("templates_page")))
    conn = get_db()
    old = conn.execute("SELECT file_path FROM templates WHERE name=?", (name,)).fetchone()
    with conn:
        conn.execute("DELETE FROM templates WHERE name=?", (name,))
        conn.execute("INSERT INTO templates (name, file_path, file_type, tags) VALUES (?,?,?,?)",
                     (name, str(path), ext, json.dumps(tags)))
    if old:
        Path(old["file_path"]).unlink(missing_ok=True)
    flash(f"Template '{name}' saved with {len(tags)} tags.", "ok")
    return redirect(safe_back(url_for("templates_page")))


@app.post("/templates/<int:tpl_id>/rename")
def rename_template(tpl_id):
    name = request.form.get("name", "").strip()
    if not name:
        flash("Name can't be empty.", "error")
    else:
        conn = get_db()
        try:
            with conn:
                conn.execute("UPDATE templates SET name=? WHERE id=?", (name, tpl_id))
            flash(f"Renamed to '{name}'.", "ok")
        except sqlite3.IntegrityError:
            flash(f"A template called '{name}' already exists.", "error")
    return redirect(safe_back(url_for("templates_page")))


@app.post("/templates/<int:tpl_id>/delete")
def delete_template(tpl_id):
    conn = get_db()
    row = conn.execute("SELECT file_path FROM templates WHERE id=?", (tpl_id,)).fetchone()
    if row:
        with conn:
            conn.execute("DELETE FROM templates WHERE id=?", (tpl_id,))
        Path(row["file_path"]).unlink(missing_ok=True)
        session.pop("last_gen", None)
        flash("Template deleted.", "ok")
    return redirect(safe_back(url_for("templates_page")))


@app.post("/templates/<int:tpl_id>/mapping")
def save_mapping(tpl_id):
    mapping = {k[4:]: v for k, v in request.form.items() if k.startswith("map_") and v}
    conn = get_db()
    with conn:
        conn.execute("UPDATE templates SET mapping=? WHERE id=?", (json.dumps(mapping), tpl_id))
    flash("Column mapping saved.", "ok")
    return redirect(safe_back(url_for("generate_page")))


# ---------- generate ----------
@app.route("/generate")
def generate_page():
    return render_template("generate.html", gen_action=url_for("generate_page"), **generate_context())


def render_document(rec, tpl, mapping):
    if tpl["file_type"] == "docx":
        content, blanks = fill_docx(tpl["file_path"], rec["data"], mapping)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        content, blanks, _ = fill_pdf(tpl["file_path"], rec["data"], mapping)
        mime = "application/pdf"
    if blanks:
        app.logger.info("Blank tags for record %s: %s", rec["id"], blanks)
    fname = f"{safe_name(tpl['name'])}_{safe_name(rec['lookup_key'])}.{tpl['file_type']}"
    return fname, content, mime


@app.post("/generate/<int:record_id>/<int:tpl_id>")
def generate(record_id, tpl_id):
    conn = get_db()
    rec = db.get_record(conn, record_id)
    tpl = conn.execute("SELECT * FROM templates WHERE id=?", (tpl_id,)).fetchone()
    if not rec or not tpl:
        abort(404)
    fname, content, mime = render_document(rec, tpl, json.loads(tpl["mapping"]))
    return send_file(io.BytesIO(content), mimetype=mime, as_attachment=True, download_name=fname)


@app.post("/generate/batch/<int:dataset_id>/<int:tpl_id>")
def generate_batch(dataset_id, tpl_id):
    conn = get_db()
    dataset = conn.execute("SELECT name FROM datasets WHERE id=?", (dataset_id,)).fetchone()
    tpl = conn.execute("SELECT * FROM templates WHERE id=?", (tpl_id,)).fetchone()
    if not dataset or not tpl:
        flash("The dataset or template was removed. Please choose it again.", "error")
        return redirect(url_for("generate_page"))

    q = request.form.get("q", "").strip()
    try:
        ids = json.loads(request.form.get("selection_ids", "[]"))
    except ValueError:
        abort(400)
    if not isinstance(ids, list) or any(type(record_id) is not int or record_id < 1 for record_id in ids):
        abort(400)

    records = db.selected_records(conn, dataset_id, q, ids, request.form.get("selection_mode") == "all")
    first = next(records, None)
    if first is None:
        flash("Select at least one record to generate.", "error")
        return redirect(url_for("generate_page", dataset=dataset_id, template=tpl_id, q=q,
                                page=request.form.get("page", 1, type=int)))

    mapping = json.loads(tpl["mapping"])
    second = next(records, None)
    if second is None:
        fname, content, mime = render_document(first, tpl, mapping)
        return send_file(io.BytesIO(content), mimetype=mime, as_attachment=True, download_name=fname)

    archive = SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
    try:
        used_names = set()
        with ZipFile(archive, mode="w", compression=ZIP_DEFLATED) as output:
            for record in chain((first, second), records):
                fname, content, _ = render_document(record, tpl, mapping)
                stem, ext = os.path.splitext(fname)
                suffix = 2
                while fname.casefold() in used_names:
                    fname = f"{stem}_{suffix}{ext}"
                    suffix += 1
                used_names.add(fname.casefold())
                output.writestr(fname, content)
        archive.seek(0)
        download_name = f"{safe_name(tpl['name'])}_{safe_name(dataset['name'])}.zip"
        return send_file(archive, mimetype="application/zip", as_attachment=True, download_name=download_name)
    except BaseException:
        archive.close()
        raise


if __name__ == "__main__":
    app.run(debug=True, port=5050)
