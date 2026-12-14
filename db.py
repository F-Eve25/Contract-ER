"""Generic storage: three fixed tables, no per-domain schema."""
import csv
import io
import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS datasets (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    key_column  TEXT NOT NULL,
    columns     TEXT NOT NULL,                 -- JSON list of CSV headers
    uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS records (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    dataset_id  INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    lookup_key  TEXT NOT NULL,                 -- value of the dataset's key column
    data        TEXT NOT NULL CHECK (json_valid(data))
);
CREATE INDEX IF NOT EXISTS idx_records_lookup ON records(dataset_id, lookup_key);
CREATE TABLE IF NOT EXISTS templates (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    file_path   TEXT NOT NULL,
    file_type   TEXT NOT NULL CHECK (file_type IN ('docx', 'pdf')),
    tags        TEXT NOT NULL,                 -- JSON list of tag names, in document order
    mapping     TEXT NOT NULL DEFAULT '{}',    -- JSON {tag: csv_column} for renamed columns
    uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path):
    conn = connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def read_csv_bytes(raw):
    """Return (headers, rows). Handles a UTF-8 BOM and skips fully blank rows."""
    text = raw.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    headers = [h.strip() for h in (reader.fieldnames or [])]
    rows = []
    for row in reader:
        clean = {(k or "").strip(): (v or "").strip() for k, v in row.items() if k}
        if any(clean.values()):
            rows.append(clean)
    return headers, rows


def import_dataset(conn, name, raw, key_column=None):
    """Create (or replace) a dataset from CSV bytes. Returns (dataset_id, row_count)."""
    headers, rows = read_csv_bytes(raw)
    if not headers:
        raise ValueError("The CSV has no header row.")
    key_column = key_column or headers[0]
    if key_column not in headers:
        raise ValueError(f"Key column '{key_column}' is not in the CSV headers.")

    with conn:  # one transaction: replace the old dataset atomically
        conn.execute("DELETE FROM datasets WHERE name = ?", (name,))
        cur = conn.execute(
            "INSERT INTO datasets (name, key_column, columns) VALUES (?, ?, ?)",
            (name, key_column, json.dumps(headers)),
        )
        dataset_id = cur.lastrowid
        conn.executemany(
            "INSERT INTO records (dataset_id, lookup_key, data) VALUES (?, ?, ?)",
            [(dataset_id, r.get(key_column, ""), json.dumps(r, ensure_ascii=False)) for r in rows],
        )
    return dataset_id, len(rows)


def _like_escape(s):
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def search_records(conn, dataset_id, query, limit=50):
    """Exact/prefix match on the key column first, then 'contains' anywhere in the row."""
    q = _like_escape(query.strip())
    rows = conn.execute(
        """
        SELECT id, lookup_key, data,
               CASE WHEN lookup_key = ?1 THEN 0
                    WHEN lookup_key LIKE ?2 ESCAPE '\\' THEN 1 ELSE 2 END AS rank
        FROM records
        WHERE dataset_id = ?3
          AND (lookup_key LIKE ?4 ESCAPE '\\' OR data LIKE ?4 ESCAPE '\\')
        ORDER BY rank, id
        LIMIT ?5
        """,
        (query.strip(), q + "%", dataset_id, "%" + q + "%", limit),
    ).fetchall()
    return [{"id": r["id"], "lookup_key": r["lookup_key"], "data": json.loads(r["data"])} for r in rows]


def get_record(conn, record_id):
    r = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "dataset_id": r["dataset_id"], "lookup_key": r["lookup_key"],
            "data": json.loads(r["data"])}
