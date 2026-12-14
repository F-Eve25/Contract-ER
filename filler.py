"""Fill tagged DOCX / PDF templates from one record (a dict of column -> value)."""
import io
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from itertools import groupby

import pymupdf
from docx import Document
from docx.enum.text import WD_UNDERLINE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.run import Run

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
# Debris left when optional tags are empty. Each match is deleted from the text.
_TIDY = [re.compile(p) for p in (
    r"(?<!\S)\d+\.[\s,;]*(?=\d+\.\s|$)",   # numbered group with no content
    r"\s*,(?=\s*,)",                          # ', ,' -> ','
    r" +(?=,)",                               # ' ,'  -> ','
    r"[ \t]*[,;][,;\s]*$",                    # trailing separators
    r"^[,;][,; ]*",                           # leading separators
    r"(?<=\S ) +",                            # doubled spaces
)]


def tidy(text):
    for pattern in _TIDY:
        text = pattern.sub("", text)
    return text


def substitute(text, resolve):
    """Replace every tag in text. Returns (new_text, list_of_blank_tags). Used by the PDF path."""
    blanks = []

    def repl(m):
        v = resolve(tag_name(m))
        if not v:
            blanks.append(tag_name(m))
        return v
    new = TAG_RE.sub(repl, text)
    return (tidy(new).strip() if blanks else new), blanks


# ---------- DOCX ----------
# A paragraph is flattened into "atoms" (one per character, tab, break or embedded object),
# edited, then written back as runs. Every atom remembers its source run, so formatting,
# images, hyperlinks and content controls survive, even when Word splits a tag across runs.
_OBJ = "\ufffc"          # stands for anything that is not text (image, field code, ...)
_SPACES = " \u00a0"
BOLD_VALUES = True       # matches the PDF output; set False to inherit the tag's weight
BLANK_WIDTH = 12         # width of an underlined blank left for an empty value


@dataclass
class _Atom:
    ch: str
    run: object                  # source <w:r>
    underlined: bool
    el: object = None            # original element for non-text content
    value: bool = False          # inserted by us
    clear_u: bool = False


def _atoms(p):
    atoms = []
    for r in p.iter(qn("w:r")):
        parent = r.getparent()
        while parent.tag != qn("w:p"):
            parent = parent.getparent()
        if parent is not p:                      # run belongs to a nested text box
            continue
        run = Run(r, None)
        u = r.rPr is not None and r.rPr.u is not None and r.rPr.u.val not in (None, WD_UNDERLINE.NONE, False)
        for child in r:
            if child.tag == qn("w:rPr"):
                continue
            if child.tag == qn("w:t"):
                atoms += [_Atom(c, run, u) for c in (child.text or "")]
            elif child.tag == qn("w:tab"):
                atoms.append(_Atom("\t", run, u, child))
            else:
                atoms.append(_Atom(_OBJ, run, u, child))
    return atoms


def _is_line(a):
    """Part of a printed blank: '_' or underlined white space."""
    return a.ch == "_" or (a.underlined and a.ch in _SPACES + "\t")


def _stretch(atoms, i, step):
    """Walk away from a tag over its blank line. Returns how many atoms belong to it."""
    n = found = 0
    while 0 <= i < len(atoms) and (_is_line(atoms[i]) or atoms[i].ch in _SPACES):
        n += 1
        if _is_line(atoms[i]):
            found = n
        i += step
    return found and n


def _write(atoms):
    """Rebuild each source run from its atoms."""
    for run, group in groupby(atoms, key=lambda a: a.run):
        for (value, clear_u), part in groupby(group, key=lambda a: (a.value, a.clear_u)):
            r = OxmlElement("w:r")
            if run._r.rPr is not None:
                r.append(deepcopy(run._r.rPr))
            new = Run(r, None)
            text = ""
            for a in part:
                if a.el is None:
                    text += a.ch
                    continue
                if text:
                    _add_text(new, text)
                    text = ""
                r.append(deepcopy(a.el))
            if text:
                _add_text(new, text)
            if clear_u:
                new.underline = False
            if value and BOLD_VALUES:
                new.bold = True
            run._r.addprevious(r)


def _add_text(run, text):
    """Append text to a run; newlines and tabs in CSV values become real breaks / tabs."""
    for piece in re.split(r"([\n\t])", text.replace("\r\n", "\n")):
        if piece == "\n":
            run._r.add_br()
        elif piece == "\t":
            run._r.add_tab()
        elif piece:
            run._r.add_t(piece).set(qn("xml:space"), "preserve")


def _fill_paragraph(p, resolve, blanks):
    atoms = _atoms(p)
    matches = list(TAG_RE.finditer("".join(a.ch for a in atoms)))
    if not matches:
        return
    sources = list(dict.fromkeys(a.run for a in atoms))
    needs_tidy = False

    # Right to left, so earlier match positions stay valid.
    for m in reversed(matches):
        s, e = m.span()
        value = resolve(tag_name(m))
        first = atoms[s]
        left, right = _stretch(atoms, s - 1, -1), _stretch(atoms, e, 1)
        underlined = any(a.underlined for a in atoms[s:e])
        if value:
            # Don't eat a line that also belongs to a neighbouring empty tag.
            before = "".join(a.ch for a in atoms[:s - left])
            after = "".join(a.ch for a in atoms[e + right:])
            prev = next((x for x in TAG_RE.finditer(before) if x.end() == len(before)), None)
            nxt = TAG_RE.match(after)
            if prev and not resolve(tag_name(prev)):
                left = 0
            if nxt and not resolve(tag_name(nxt)):
                right = 0
            new = [_Atom(c, first.run, False, value=True, clear_u=underlined) for c in value]
            lo, hi = s - left, e + right
            # Keep words apart once the line between them is gone.
            if left and lo > 0 and not atoms[lo - 1].ch.isspace() and atoms[lo - 1].ch not in "([$\"\u201c":
                new.insert(0, _Atom(" ", first.run, False, clear_u=True))
            if right and hi < len(atoms) and (atoms[hi].ch.isalnum() or atoms[hi].ch == "("):
                new.append(_Atom(" ", first.run, False, clear_u=True))
            # Images etc. caught inside the range are kept.
            new += [a for a in atoms[lo:hi] if a.ch == _OBJ]
            atoms[lo:hi] = new
        else:
            blanks.append(tag_name(m))
            if underlined and not (left or right):       # keep a line to write on
                atoms[s:e] = [_Atom("\u00a0", first.run, True) for _ in range(BLANK_WIDTH)]
            else:
                atoms[s:e] = []
                needs_tidy |= not (left or right or underlined)

    if needs_tidy:
        for pattern in _TIDY:
            # '_' masks underlined blanks so tidying never removes them.
            text = "".join("_" if _is_line(a) else a.ch for a in atoms)
            for m in reversed(list(pattern.finditer(text))):
                del atoms[m.start():m.end()]

    _write(atoms)
    for run in sources:
        run._r.getparent().remove(run._r)


def fill_docx(path, record, mapping=None):
    """Returns (bytes, blank_tags).

    Filled values are printed in bold and the blank line around them ('____' or underline
    formatting) is removed. Empty values keep their line. Long values wrap and push the
    rest of the document down."""
    resolve = make_resolver(record, mapping or {})
    doc = Document(path)
    blanks = []
    for p in iter_docx_all(doc):
        _fill_paragraph(p, resolve, blanks)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue(), sorted(set(blanks))


# ---------- PDF ----------
_FONTS = {  # base-14 codes: regular, bold, italic, bold-italic
    "times": ("tiro", "tibo", "tiit", "tibi"),
    "helv": ("helv", "hebo", "heit", "hebi"),
    "cour": ("cour", "cobo", "coit", "cobi"),
}


def _family(fontname):
    n = (fontname or "").lower()
    if "courier" in n or "mono" in n:
        return "cour"
    if any(k in n for k in ("helvetica", "arial", "sans", "calibri", "verdana")):
        return "helv"
    return "times"


def _font_code(fontname, bold=None):
    n = (fontname or "").lower()
    is_bold = ("bold" in n) if bold is None else bold
    is_ital = "italic" in n or "oblique" in n
    return _FONTS[_family(n)][(1 if is_bold else 0) + (2 if is_ital else 0)]


def _collect(page):
    """Every character on the page with its box, origin, font and size."""
    chars, spans = [], []
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for sp in line["spans"]:
                idx = []
                for ch in sp["chars"]:
                    chars.append({"i": len(chars), "c": ch["c"], "rect": pymupdf.Rect(ch["bbox"]),
                                  "origin": ch["origin"], "font": sp["font"], "size": sp["size"],
                                  "color": sp["color"]})
                    idx.append(len(chars) - 1)
                spans.append({"text": "".join(c["c"] for c in chars[idx[0]:idx[-1] + 1]) if idx else "",
                              "rect": pymupdf.Rect(sp["bbox"]), "origin": sp["origin"],
                              "size": sp["size"], "font": sp["font"], "idx": idx})
    return chars, spans


def _same_line(a, b):
    overlap = min(a.y1, b.y1) - max(a.y0, b.y0)
    return overlap >= 0.5 * min(a.height, b.height)


def _underscore_runs(chars, tag_ids, rect):
    """Printed blank lines ('____') on the tag's line that touch the tag. They get removed
    when the field is filled, so no underline is left around the value."""
    cand = sorted((c for c in chars if c["c"] == "_" and c["i"] not in tag_ids
                   and _same_line(c["rect"], rect)), key=lambda c: c["rect"].x0)
    runs, cur = [], []
    for c in cand:
        if cur and c["rect"].x0 - cur[-1]["rect"].x1 > 2.0:
            runs.append(cur)
            cur = []
        cur.append(c)
    if cur:
        runs.append(cur)
    return [r for r in runs if r[-1]["rect"].x1 >= rect.x0 - 2 and r[0]["rect"].x0 <= rect.x1 + 2]


def _next_x(chars, skip, rect, after_x):
    xs = [c["rect"].x0 for c in chars if c["i"] not in skip and c["c"].strip()
          and c["rect"].x0 >= after_x - 0.5 and _same_line(c["rect"], rect)]
    return min(xs) if xs else None


def _nearest_font(chars, skip, rect):
    near = [c for c in chars if c["i"] not in skip and c["c"].strip() and _same_line(c["rect"], rect)]
    if not near:
        return None
    return min(near, key=lambda c: min(abs(c["rect"].x1 - rect.x0), abs(c["rect"].x0 - rect.x1)))["font"]


def _union(chars, a, b):
    r = pymupdf.Rect(chars[a]["rect"])
    for k in range(a + 1, b):
        r |= chars[k]["rect"]
    return r


def _build_jobs(chars, spans, tag_ids, resolve):
    """Turn tagged spans into fill jobs. Normally one job per span, but a span that holds tags
    for two different printed blanks is split so each blank gets its own value."""
    units = []                                   # one per tag occurrence
    for si, sp in enumerate(spans):
        ms = list(TAG_RE.finditer(sp["text"]))
        if not ms:
            continue
        ok = len(sp["text"]) == len(sp["idx"])    # one character per code point
        for m in ms:
            a, b = (sp["idx"][m.start()], sp["idx"][m.end() - 1] + 1) if ok else (sp["idx"][0], sp["idx"][-1] + 1)
            units.append({"si": si, "m": m, "rect": _union(chars, a, b), "ok": ok,
                          "filled": bool(resolve(tag_name(m))), "runs": []})

    # Each printed blank belongs to the filled tag that overlaps it most.
    claims = {}
    for u in units:
        if not u["filled"]:
            continue
        for run in _underscore_runs(chars, tag_ids, u["rect"]):
            ov = min(run[-1]["rect"].x1, u["rect"].x1) - max(run[0]["rect"].x0, u["rect"].x0)
            key = run[0]["i"]
            if key not in claims or ov > claims[key][0]:
                claims[key] = (ov, u, run)
    for ov, u, run in claims.values():
        u["runs"].append(run)

    jobs = []
    for si, sp in enumerate(spans):
        mine = [u for u in units if u["si"] == si]
        if not mine:
            continue
        groups = [[mine[0]]]
        for u in mine[1:]:
            cur = groups[-1]
            split = u["ok"] and u["runs"] and any(x["runs"] for x in cur)
            (groups.append([u]) if split else cur.append(u))
        for g, grp in enumerate(groups):
            if len(groups) == 1 or not grp[0]["ok"]:
                lo, hi = 0, len(sp["text"])
            else:
                lo = 0 if g == 0 else groups[g - 1][-1]["m"].end()
                hi = len(sp["text"]) if g == len(groups) - 1 else grp[-1]["m"].end()
            ids = sp["idx"][lo:hi]
            jobs.append({"text": sp["text"][lo:hi], "ids": ids, "rect": _union(chars, ids[0], ids[-1] + 1),
                         "origin": chars[ids[0]]["origin"], "size": sp["size"], "font": sp["font"],
                         "filled": any(u["filled"] for u in grp),
                         "runs": sorted((r for u in grp for r in u["runs"]), key=lambda r: r[0]["rect"].x0)})
    return jobs


def fill_pdf(path, record, mapping=None, min_font=6.5):
    """Returns (bytes, blank_tags, warnings).

    Filled values are printed in bold, at the size of the surrounding text, and the printed
    blank line ('____') under them is removed. Blank values leave the underline alone. Only
    the tag text (and the blank being filled) is removed; neighbouring words that the tag's
    box happens to overlap are put back."""
    resolve = make_resolver(record, mapping or {})
    blanks, warnings = [], []
    doc = pymupdf.open(path)
    for pno, page in enumerate(doc, start=1):
        chars, spans = _collect(page)
        tag_ids = {i for s in spans if TAG_RE.search(s["text"]) for i in s["idx"]}
        if not tag_ids:
            continue
        jobs = _build_jobs(chars, spans, tag_ids, resolve)
        remove, rects, plan = set(tag_ids), [], []
        for j in jobs:
            new, b = substitute(j["text"], resolve)
            blanks += b
            rects.append(j["rect"])
            for run in j["runs"]:
                remove |= {c["i"] for c in run}
                rects.append(pymupdf.Rect(run[0]["rect"].x0 + 0.4, run[0]["rect"].y0 + 0.4,
                                          run[-1]["rect"].x1 - 0.4, run[0]["rect"].y1 - 0.4))
            plan.append((j, new))

        for r in rects:
            page.add_redact_annot(r, fill=False)          # remove text only, paint nothing
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE,
                              graphics=pymupdf.PDF_REDACT_LINE_ART_NONE)

        # Put back printed characters that sat under a redaction box but were not meant to go.
        after, _ = _collect(page)
        alive = {}
        for c in after:
            alive.setdefault(c["c"], []).append((c["rect"].x0, c["rect"].y0))
        for c in chars:
            if c["i"] in remove or not c["c"].strip() or not any(c["rect"].intersects(r) for r in rects):
                continue
            if any(abs(x - c["rect"].x0) < 0.6 and abs(y - c["rect"].y0) < 0.6 for x, y in alive.get(c["c"], [])):
                continue
            try:
                page.insert_text(c["origin"], c["c"], fontname=_font_code(c["font"]),
                                 fontsize=c["size"], color=pymupdf.sRGB_to_pdf(c["color"]))
            except Exception:
                warnings.append(f"page {pno}: could not restore '{c['c']}' next to a field")

        # Write the values.
        for j, new in plan:
            if not new.strip():
                continue
            runs = j["runs"]
            if runs:
                left, right = runs[0][0]["rect"].x0, runs[-1][-1]["rect"].x1
                size, base_y = runs[0][0]["size"], runs[0][0]["origin"][1]
                fontname, after_x = runs[0][0]["font"], right
            else:
                left, right = j["origin"][0], None
                size, base_y = j["size"], j["origin"][1]
                fontname = _nearest_font(chars, remove, j["rect"]) or j["font"]
                after_x = j["rect"].x1
            code = _font_code(fontname, bold=True)
            nxt = _next_x(chars, remove, j["rect"], after_x)
            limit = (nxt - 3) if nxt is not None else page.rect.width - 36
            room = max(right - left, limit - left) if runs else limit - left
            while size > min_font and pymupdf.get_text_length(new, fontname=code, fontsize=size) > room:
                size -= 0.25
            width = pymupdf.get_text_length(new, fontname=code, fontsize=size)
            if width > room + 0.5:
                warnings.append(f"page {pno}: value is longer than its space: {new[:40]}...")
            x = left
            if runs and (right - left) < 70 and width < (right - left):
                x = left + ((right - left) - width) / 2         # short blank: centre the value
            page.insert_text((x, base_y), new, fontname=code, fontsize=size, color=(0, 0, 0))
    out = doc.tobytes(garbage=3, deflate=True)
    doc.close()
    return out, sorted(set(blanks)), warnings
