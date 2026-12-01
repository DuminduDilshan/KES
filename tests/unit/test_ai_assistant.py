"""Tests for KES v0.8 AI & Datasheet Engineering Assistant."""

from __future__ import annotations

from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from application.application_context import ApplicationContext
from application.main_window import KESMainWindow
from core.exceptions import KESError
from core.services.ai_service import EngineeringAssistantService
from modules.ai_assistant.page import AIAssistantPage


def _make_text_pdf(path: Path, pages: list[str]) -> Path:
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    for text in pages:
        page = writer.add_blank_page(width=595, height=842)
        res = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})})
        page[NameObject("/Resources")] = res
        safe = text.replace("(", "\\(").replace(")", "\\)")
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 50 750 Td ({safe}) Tj ET".encode("latin-1"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    with path.open("wb") as fh:
        writer.write(fh)
    return path


def test_pdf_ingestion_page_citations_missing_flags_and_approval_gates(qtbot, tmp_path):
    pdf = _make_text_pdf(
        tmp_path / "ESP32_S3_Datasheet.pdf",
        [
            "Section 1 Pin Descriptions: Pin 1 GND ground, Pin 2 3V3 power supply 3.0V to 3.6V.",
            "Section 4 Absolute Maximum Ratings: VDD3P3 -0.3V to 3.6V, Tstorage -40C to 150C.",
            "Section 7 Package Dimensions: 18.0 mm x 25.5 mm x 3.1 mm module outline.",
        ],
    )
    blank_pdf = _make_text_pdf(tmp_path / "scanned.pdf", [""])

    ctx = ApplicationContext()
    svc = EngineeringAssistantService(ctx.db)

    rep = svc.ingest_pdf(pdf, title="ESP32-S3-WROOM-1")
    assert rep.page_count == 3
    assert not rep.low_confidence
    by_sec = {s.section: s for s in rep.sections}
    assert by_sec["Pin Descriptions"].page_number == 1
    assert by_sec["Absolute Maximum Ratings"].page_number == 2
    assert by_sec["Package Dimensions"].page_number == 3

    ans = svc.query_datasheets("VDD3P3 maximum ratings", datasheet_id=rep.datasheet_id)
    assert ans.citations and ans.citations[0].page_number == 2
    assert "[ESP32-S3-WROOM-1, p. 2]" in ans.manufacturer_facts[0]

    # Querying a parameter absent from the PDF must flag missing info and never invent values
    missing = svc.query_datasheets("JESD22-A114 latchup current", datasheet_id=rep.datasheet_id)
    assert missing.citations == []
    assert missing.missing_info_flags

    # External LLM call without explicit user consent is strictly blocked
    with pytest.raises(KESError, match="consent"):
        svc.query_datasheets("VDD3P3", use_external_llm=True, user_consented=False)

    # Blank/scanned PDF sets low_confidence
    scanned = svc.ingest_pdf(blank_pdf)
    assert scanned.low_confidence

    # Circuit proposal starts unapproved and refuses to write until approved
    prop = svc.generate_circuit_proposal("ESP32-S3 3.3V USB-C interface")
    assert not prop.approved
    with pytest.raises(KESError, match="approved"):
        svc.save_approved_proposal(prop, tmp_path / "out.md")
    prop.approved = True
    out = svc.save_approved_proposal(prop, tmp_path / "out.md")
    assert out.is_file() and "Validation Checklist" in out.read_text(encoding="utf-8")

    win = KESMainWindow(ctx)
    qtbot.addWidget(win)
    win.open_module("AI Assistant")
    assert isinstance(win._pages_by_name["AI Assistant"], AIAssistantPage)
    ctx.shutdown()
