"""Tag syntax and tag extraction. Change TAG_RE here if your tags look different."""
import re

import pymupdf
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn

# Matches  ~<column_name|\   (your PDF)   and   @column_name$   (the style in your schema comments)
TAG_RE = re.compile(r"~<\s*(?P<a>\w+)\s*\|\\|@(?P<b>\w+)\$")


def tag_name(match):
    return match.group("a") or match.group("b")


def iter_docx_all(doc):
    """Every <w:p> in the body, headers and footers, including table cells,
    text boxes and content controls."""
    roots = [doc.element.body]
    for rel in doc.part.rels.values():
        if rel.reltype in (RT.HEADER, RT.FOOTER):
            roots.append(rel.target_part.element)
    for root in roots:
        yield from list(root.iter(qn("w:p")))


def paragraph_text(p):
    """Text of one paragraph, without the text of boxes nested inside it."""
    out = []
    for t in p.iter(qn("w:t")):
        parent = t.getparent()
        while parent.tag != qn("w:p"):
            parent = parent.getparent()
        if parent is p:
            out.append(t.text or "")
    return "".join(out)


def extract_tags(path, file_type):
    """Unique tag names in document order."""
    found = []
    if file_type == "docx":
        doc = Document(path)
        for p in iter_docx_all(doc):
            found += [tag_name(m) for m in TAG_RE.finditer(paragraph_text(p))]
    else:
        with pymupdf.open(path) as doc:
            for page in doc:
                found += [tag_name(m) for m in TAG_RE.finditer(page.get_text())]
    return list(dict.fromkeys(found))
