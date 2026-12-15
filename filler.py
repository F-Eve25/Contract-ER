"""Fill tagged DOCX / PDF templates from one record (a dict of column -> value)."""
import io
import re
from datetime import date

import pymupdf
from docx import Document

from tags import TAG_RE, tag_name, iter_docx_all

ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


# ---------- values ----------
def derive_fields(record):
    """For every 'x_date' column holding an ISO date, add x_day / x_month / x_yy / x_year
    unless the record already has them (so 'not printed' date columns just work)."""
    out = dict(record)
    for col, val in record.items():
        if col.endswith("_date") and ISO_DATE.match(val or ""):
            d = date.fromisoformat(val)
            base = col[: -len("_date")]
            for suffix, v in (("day", str(d.day)), ("month", d.strftime("%B")),
                              ("yy", d.strftime("%y")), ("year", str(d.year))):
                if not out.get(f"{base}_{suffix}"):
                    out[f"{base}_{suffix}"] = v
    return out


def derived_names(columns):
    names = set()
    for col in columns:
        if col.endswith("_date"):
            base = col[: -len("_date")]
            names |= {f"{base}_{s}" for s in ("day", "month", "yy", "year")}
    return names


def format_value(v):
    v = (v or "").strip()
    if ISO_DATE.match(v):                       # 2025-05-22 -> 22 May 2025
        d = date.fromisoformat(v)
        return f"{d.day} {d.strftime('%B %Y')}"
    return v


def make_resolver(record, mapping):
    data = derive_fields(record)

    def resolve(tag):
        col = mapping.get(tag, tag)
        return format_value(data.get(col, ""))
    return resolve


# ---------- cleaning up after blank values ----------
def tidy(text):
    """Remove the debris left when optional tags are empty ('2. , ,', doubled commas...)."""
    text = re.sub(r"(?<!\S)\d+\.[\s,;]*(?=\d+\.\s|$)", "", text)   # numbered group with no content
    text = re.sub(r"\s*,(?:\s*,)+", ",", text)                      # ', ,' -> ','
    text = re.sub(r"\s+,", ",", text)                               # ' ,'  -> ','
    text = re.sub(r"[,;\s]+$", "", text)                            # trailing separators
    text = re.sub(r"^[,;\s]+", "", text)                            # leading separators
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text


def substitute(text, resolve):
    """Replace every tag in text. Returns (new_text, list_of_blank_tags)."""
    blanks = []

    def repl(m):
        v = resolve(tag_name(m))
        if not v:
            blanks.append(tag_name(m))
        return v
    new = TAG_RE.sub(repl, text)
    return (tidy(new) if blanks else new), blanks


# ---------- DOCX ----------
def _fill_paragraph(par, resolve, blanks):
    runs = par.runs
    full = "".join(r.text for r in runs)
    matches = list(TAG_RE.finditer(full))
    if not matches:
        return
    values = [resolve(tag_name(m)) for m in matches]
    blanks += [tag_name(m) for m, v in zip(matches, values) if not v]

    if any(not v for v in values):
        # Optional field left empty: rewrite the paragraph and tidy separators.
        new, _ = substitute(full, resolve)
        runs[0].text = new
        for r in runs[1:]:
            r.text = ""
        return

    # Normal case: replace in place so each run keeps its formatting. Tags can be split
    # across runs (Word does this), so map each match onto the runs it spans.
    bounds, pos = [], 0
    for r in runs:
        bounds.append((pos, pos + len(r.text)))
        pos += len(r.text)
    for m, v in reversed(list(zip(matches, values))):
        s, e = m.span()
        first = True
        for run, (bs, be) in zip(runs, bounds):
            if be <= s or bs >= e:
                continue
            t = run.text
            run.text = t[: max(s, bs) - bs] + (v if first else "") + t[min(e, be) - bs:]
            first = False


def fill_docx(path, record, mapping=None):
    """Returns (bytes, blank_tags)."""
    resolve = make_resolver(record, mapping or {})
    doc = Document(path)
    blanks = []
    for p in iter_docx_all(doc):
        _fill_paragraph(p, resolve, blanks)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), sorted(set(blanks))


# ---------- PDF ----------
def fill_pdf(path, record, mapping=None, min_font=5.0):
    """Returns (bytes, blank_tags, warnings). Each text span that contains a tag is wiped
    and re-written in the same font size at the same position (shrunk to fit if needed)."""
    resolve = make_resolver(record, mapping or {})
    font = pymupdf.Font("tiro")  # built-in Times; swap for a TTF if you need non-Latin text
    blanks, warnings = [], []
    doc = pymupdf.open(path)
    for pno, page in enumerate(doc, start=1):
        jobs = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                for span in line["spans"]:
                    if TAG_RE.search(span["text"]):
                        jobs.append(span)
        for span in jobs:
            page.add_redact_annot(pymupdf.Rect(span["bbox"]), fill=(1, 1, 1))
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)
        for span in jobs:
            new, b = substitute(span["text"], resolve)
            blanks += b
            x, y = span["origin"]
            size = span["size"]
            room = page.rect.width - 36 - x
            while size > min_font and font.text_length(new, fontsize=size) > room:
                size -= 0.25
            if font.text_length(new, fontsize=size) > room:
                warnings.append(f"page {pno}: text may run past the margin: {new[:40]}...")
            page.insert_text((x, y), new, fontname="tiro", fontsize=size, color=(0, 0, 0))
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out, sorted(set(blanks)), warnings
