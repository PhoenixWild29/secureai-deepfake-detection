"""PDF export for a SecureAI Verify evidence record."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

from fpdf import FPDF


def render_verify_evidence_pdf(
    *,
    request_id: str,
    org_id: str,
    status: str,
    display_summary: str,
    action: Mapping[str, Any],
    payload_sha256: str,
    signature: str | None,
    key_id: str | None,
    algorithm: str | None,
    decided_at: datetime | None,
    created_at: datetime,
) -> bytes:
    pdf = FPDF(format="A4")
    pdf.core_fonts_encoding = "cp1252"
    pdf.set_title("SecureAI Verify Evidence")
    pdf.set_author("SecureAI")
    pdf.set_creator("SecureAI")
    pdf.set_subject(_pdf_text(request_id))
    pdf.set_margins(18, 18, 18)
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()

    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, "SecureAI Verify Evidence", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(1)

    rows = (
        ("Request", request_id),
        ("Workspace", org_id),
        ("Status", status),
        ("Summary", display_summary),
        ("Action type", str(action.get("action_type", ""))),
        ("Origin", str(action.get("origin", ""))),
        ("Initiator", str(action.get("initiator_id", ""))),
        ("Payload SHA-256", payload_sha256),
        ("Created", _iso(created_at)),
        ("Decided", _iso(decided_at) if decided_at else "n/a"),
        ("Key id", key_id or "n/a"),
        ("Algorithm", algorithm or "n/a"),
        ("Signature", signature or "n/a"),
    )
    for label, value in rows:
        _row(pdf, label, value)

    pdf.ln(2)
    pdf.set_font("Helvetica", "B", 12)
    pdf.cell(0, 8, "Parameters", new_x="LMARGIN", new_y="NEXT")
    parameters = action.get("parameters")
    if isinstance(parameters, Mapping) and parameters:
        for key, value in parameters.items():
            _row(pdf, str(key), str(value))
    else:
        pdf.set_font("Helvetica", "", 11)
        pdf.cell(0, 7, "No parameters.", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    pdf.set_font("Helvetica", "", 9)
    pdf.multi_cell(
        0,
        5,
        _pdf_text(
            "This document is an Ed25519-signed evidence record from SecureAI Verify. "
            "It shows that an enrolled passkey approved the canonical action object. "
            "It is not a bank guarantee."
        ),
    )
    return bytes(pdf.output())


def _row(pdf: FPDF, label: str, value: str) -> None:
    pdf.set_font("Helvetica", "B", 11)
    pdf.cell(42, 7, _pdf_text(label), new_x="RIGHT", new_y="TOP")
    pdf.set_font("Helvetica", "", 11)
    text = value if len(value) <= 240 else f"{value[:237]}..."
    pdf.multi_cell(0, 7, _pdf_text(text), align="LEFT", new_x="LMARGIN", new_y="NEXT")


def _iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    else:
        value = value.astimezone(timezone.utc)
    return value.isoformat()


def _pdf_text(value: str) -> str:
    return value.encode("cp1252", errors="replace").decode("cp1252")
