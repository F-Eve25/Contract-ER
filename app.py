import io
import json
import os
import re
import uuid
from pathlib import Path

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, url_for)

import db
from filler import derived_names, fill_docx, fill_pdf
from tags import extract_tags

BASE = Path(__file__).parent
DATA_DIR = BASE / "instance"
TEMPLATE_DIR = DATA_DIR / "templates"
DB_PATH = DATA_DIR / "contracts.db"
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


def safe_name(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s).strip("_") or "contract"


@app.route("/")
def index():
    conn = get_db()
    datasets = [dict(r, columns=json.loads(r["columns"]),
                     n=conn.execute("SELECT COUNT(*) FROM records WHERE dataset_id=?", (r["id"],)).fetchone()[0])
                for r in conn.execute("SELECT * FROM datasets ORDER BY id DESC")]
    templates = [dict(r, tags=json.loads(r["tags"])) for r in conn.execute("SELECT * FROM templates ORDER BY id DESC")]
    return render_template("index.html", datasets=datasets, templates=templates)


@app.post("/datasets/upload")
def upload_dataset():
    f = request.files.get("file")
    name = request.form.get("name", "").strip()
    if not f or not f.filename.lower().endswith(".csv"):
        flash("Please choose a .csv file.", "error")
        return redirect(url_for("index"))
    name = name or Path(f.filename).stem
    try:
        _, n = db.import_dataset(get_db(), name, f.read(), request.form.get("key_column", "").strip() or None)
        flash(f"Loaded {n} records into '{name}'.", "ok")
    except (ValueError, UnicodeDecodeError) as e:
        flash(f"Could not load CSV: {e}", "error")
    return redirect(url_for("index"))


@app.post("/templates/upload")
def upload_template():
    f = request.files.get("file")
    ext = Path(f.filename).suffix.lower().lstrip(".") if f else ""
    if ext not in ("docx", "pdf"):
        flash("Templates must be .docx or .pdf.", "error")
        return redirect(url_for("index"))
    name = request.form.get("name", "").strip() or Path(f.filename).stem
    path = TEMPLATE_DIR / f"{uuid.uuid4().hex}.{ext}"
    f.save(path)
    try:
        tags = extract_tags(path, ext)
    except Exception as e:  # corrupt or password-protected file
        path.unlink(missing_ok=True)
        flash(f"Could not read the template: {e}", "error")
        return redirect(url_for("index"))
    if not tags:
        path.unlink(missing_ok=True)
        flash("No tags found in that file. Check the tag syntax in tags.py.", "error")
        return redirect(url_for("index"))
    conn = get_db()
    old = conn.execute("SELECT file_path FROM templates WHERE name=?", (name,)).fetchone()
    with conn:
        conn.execute("DELETE FROM templates WHERE name=?", (name,))
        conn.execute("INSERT INTO templates (name, file_path, file_type, tags) VALUES (?,?,?,?)",
                     (name, str(path), ext, json.dumps(tags)))
    if old:
        Path(old["file_path"]).unlink(missing_ok=True)
    flash(f"Template '{name}' saved with {len(tags)} tags.", "ok")
    return redirect(url_for("index"))


@app.route("/generate")
def generate_page():
    conn = get_db()
    ds_id, tpl_id = request.args.get("dataset", type=int), request.args.get("template", type=int)
    q = request.args.get("q", "").strip()
    ds = conn.execute("SELECT * FROM datasets WHERE id=?", (ds_id,)).fetchone() if ds_id else None
    tpl = conn.execute("SELECT * FROM templates WHERE id=?", (tpl_id,)).fetchone() if tpl_id else None
    if not ds or not tpl:
        flash("Pick a dataset and a template first.", "error")
        return redirect(url_for("index"))
    columns, tags = json.loads(ds["columns"]), json.loads(tpl["tags"])
    mapping = json.loads(tpl["mapping"])
    available = set(columns) | derived_names(columns)
    missing = [t for t in tags if mapping.get(t, t) not in available]
    used = {mapping.get(t, t) for t in tags}
    unused = [c for c in columns if c not in used and c not in derived_names(columns)]
    results = db.search_records(conn, ds_id, q) if q else []
    return render_template("generate.html", ds=ds, tpl=tpl, q=q, columns=columns, missing=missing,
                           unused=unused, mapping=mapping, results=results, key_col=ds["key_column"])


@app.post("/templates/<int:tpl_id>/mapping")
def save_mapping(tpl_id):
    mapping = {k[4:]: v for k, v in request.form.items() if k.startswith("map_") and v}
    conn = get_db()
    with conn:
        conn.execute("UPDATE templates SET mapping=? WHERE id=?", (json.dumps(mapping), tpl_id))
    flash("Column mapping saved.", "ok")
    return redirect(request.form.get("back") or url_for("index"))


@app.post("/generate/<int:record_id>/<int:tpl_id>")
def generate(record_id, tpl_id):
    conn = get_db()
    rec = db.get_record(conn, record_id)
    tpl = conn.execute("SELECT * FROM templates WHERE id=?", (tpl_id,)).fetchone()
    if not rec or not tpl:
        abort(404)
    mapping = json.loads(tpl["mapping"])
    if tpl["file_type"] == "docx":
        content, blanks = fill_docx(tpl["file_path"], rec["data"], mapping)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    else:
        content, blanks, _ = fill_pdf(tpl["file_path"], rec["data"], mapping)
        mime = "application/pdf"
    if blanks:
        app.logger.info("Blank tags for record %s: %s", record_id, blanks)
    fname = f"{safe_name(tpl['name'])}_{safe_name(rec['lookup_key'])}.{tpl['file_type']}"
    return send_file(io.BytesIO(content), mimetype=mime, as_attachment=True, download_name=fname)


if __name__ == "__main__":
    app.run(debug=True)
