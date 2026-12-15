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


_SEARCH_FILTER = r"""
    r.dataset_id = :dataset
    AND (:query = '' OR r.lookup_key LIKE :contains ESCAPE '\'
         OR EXISTS (SELECT 1 FROM json_each(r.data) j WHERE j.value LIKE :contains ESCAPE '\'))
"""


def _search_params(dataset_id, query):
    raw = query.strip()
    q = _like_escape(raw)
    return {"dataset": dataset_id, "query": raw, "prefix": q + "%", "contains": "%" + q + "%"}


def count_records(conn, dataset_id, query):
    return conn.execute(
        f"SELECT COUNT(*) FROM records r WHERE {_SEARCH_FILTER}",
        _search_params(dataset_id, query),
    ).fetchone()[0]


def _search_rows(conn, dataset_id, query, limit=-1, offset=0, ids=None, all_selected=False):
    params = _search_params(dataset_id, query)
    params.update(limit=limit, offset=offset, ids=ids, all_selected=all_selected)
    return conn.execute(
        rf"""
        SELECT r.id, r.lookup_key, r.data,
               CASE WHEN :query = '' OR lower(r.lookup_key) = lower(:query) THEN 0
                    WHEN r.lookup_key LIKE :prefix ESCAPE '\' THEN 1
                    WHEN r.lookup_key LIKE :contains ESCAPE '\' THEN 2 ELSE 3 END AS rank
        FROM records r
        WHERE {_SEARCH_FILTER}
          AND (:ids IS NULL OR (r.id IN (SELECT value FROM json_each(:ids))) != :all_selected)
        ORDER BY rank, r.id
        LIMIT :limit OFFSET :offset
        """,
        params,
    )


def _search_record(row):
    return {"id": row["id"], "lookup_key": row["lookup_key"], "data": json.loads(row["data"])}


def search_records(conn, dataset_id, query, limit=50, offset=0):
    """Rank exact key matches first, then key prefixes, then other matching values."""
    return [_search_record(row) for row in _search_rows(conn, dataset_id, query, limit, offset)]


def selected_records(conn, dataset_id, query, ids, all_selected):
    """Within the search, include the given IDs or exclude them when all is selected."""
    for row in _search_rows(conn, dataset_id, query, ids=json.dumps(ids), all_selected=all_selected):
        yield _search_record(row)


def get_record(conn, record_id):
    r = conn.execute("SELECT * FROM records WHERE id = ?", (record_id,)).fetchone()
    if not r:
        return None
    return {"id": r["id"], "dataset_id": r["dataset_id"], "lookup_key": r["lookup_key"],
            "data": json.loads(r["data"])}


def list_datasets(conn):
    out = []
    for r in conn.execute("SELECT * FROM datasets ORDER BY name COLLATE NOCASE"):
        n = conn.execute("SELECT COUNT(*) FROM records WHERE dataset_id=?", (r["id"],)).fetchone()[0]
        out.append(dict(r, columns=json.loads(r["columns"]), n=n))
    return out


def rename_dataset(conn, ds_id, new_name):
    with conn:
        conn.execute("UPDATE datasets SET name=? WHERE id=?", (new_name, ds_id))


def delete_dataset(conn, ds_id):
    with conn:  # records go too (ON DELETE CASCADE)
        conn.execute("DELETE FROM datasets WHERE id=?", (ds_id,))
