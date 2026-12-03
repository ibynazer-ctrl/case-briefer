"""Export a brief to Markdown or Word."""

from __future__ import annotations

import io
from datetime import date

from .brief import SECTIONS

STATUS_LABEL = {"verified": "Verified", "close": "Close match",
                "too_short": "Too short to support the point", "not_found": "NOT FOUND in opinion"}
DISCLAIMER = (
    "AI-generated brief for study and research. Not legal advice. "
    "Check every statement against the full opinion before relying on it."
)


def _caption(brief: dict) -> str:
    bits = [brief.get("citation"), brief.get("court"), brief.get("year")]
    return " | ".join(b for b in bits if b)


def to_markdown(brief: dict, checks: dict) -> str:
    out = [f"# {brief.get('case_name', 'Case Brief')}"]
    if cap := _caption(brief):
        out.append(f"*{cap}*")
    if brief.get("parties"):
        out.append(f"\n**Parties:** {brief['parties']}")
    if brief.get("bottom_line"):
        out.append(f"\n**Bottom line:** {brief['bottom_line']}")
    for key, heading, _ in SECTIONS:
        section = brief.get(key) or {}
        out.append(f"\n## {heading}\n\n{section.get('summary', '')}")
        for quote, status, _ in checks.get(key, []):
            out.append(f'\n> "{quote}"  \n> *({STATUS_LABEL[status]})*')
    out.append(f"\n---\n*{DISCLAIMER} Generated {date.today():%B %d, %Y}.*")
    return "\n".join(out)


def to_docx(brief: dict, checks: dict) -> bytes:
    from docx import Document
    from docx.shared import Pt, RGBColor

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Times New Roman"
    style.font.size = Pt(12)

    doc.add_heading(brief.get("case_name", "Case Brief"), level=0)
    if cap := _caption(brief):
        doc.add_paragraph(cap).runs[0].italic = True
    for label, key in (("Parties: ", "parties"), ("Bottom line: ", "bottom_line")):
        if brief.get(key):
            p = doc.add_paragraph()
            p.add_run(label).bold = True
            p.add_run(brief[key])

    for key, heading, _ in SECTIONS:
        section = brief.get(key) or {}
        doc.add_heading(heading, level=1)
        doc.add_paragraph(section.get("summary", ""))
        for quote, status, _ in checks.get(key, []):
            p = doc.add_paragraph(style="Quote") if "Quote" in doc.styles else doc.add_paragraph()
            p.add_run(f"“{quote}” ")
            tag = p.add_run(f"({STATUS_LABEL[status]})")
            tag.italic = True
            tag.font.size = Pt(9)
            if status == "not_found":
                tag.font.color.rgb = RGBColor(0xB0, 0x00, 0x20)

    doc.add_paragraph()
    note = doc.add_paragraph(DISCLAIMER)
    note.runs[0].italic = True
    note.runs[0].font.size = Pt(9)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
