"""Datasheet & Engineering Assistant service (spec §14 & §23).

Reliability & security guarantees:
- Works completely offline using verbatim PDF text extraction and KES component/pin data.
- Every datasheet claim carries an explicit ``[Title, p. N]`` page citation.
- Clearly separates manufacturer datasheet text from assistant interpretation.
- Never invents pinouts or electrical ratings; flags missing information explicitly.
- External LLM calls are optional, disabled by default, read API keys only from
  ``KES_LLM_API_KEY`` (never stored in DB), and require ``user_consented=True``.
- Circuit proposals start ``approved=False`` and require explicit engineer approval
  before saving to a project folder.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import requests
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from core.exceptions import KESError
from core.services.schematic_service import ERC_CAUSE_HINTS
from database.database import Database
from database.models import Component, Datasheet, DatasheetPage, SymbolLibrary
from integrations.kicad_library_parser import parse_symbol_library

MAX_PDF_BYTES = 100 * 1024 * 1024  # 100 MB safety cap

SECTION_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("Pin Descriptions", ("pin description", "pin definitions", "pinout", "pin configuration", "pin layout")),
    ("Absolute Maximum Ratings", ("absolute maximum ratings", "maximum ratings")),
    ("Recommended Operating Conditions", ("recommended operating conditions", "operating conditions")),
    ("Electrical Characteristics", ("electrical characteristics", "dc characteristics")),
    ("Typical Application Circuit", ("typical application", "application circuit", "reference schematic")),
    ("Package Dimensions", ("package dimensions", "mechanical dimensions", "physical dimensions", "package outline")),
]


@dataclass
class CitedExcerpt:
    datasheet_title: str
    page_number: int
    section: str
    verbatim_excerpt: str

    @property
    def citation(self) -> str:
        return f"[{self.datasheet_title}, p. {self.page_number}]"


@dataclass
class DatasheetReport:
    datasheet_id: int
    title: str
    page_count: int
    low_confidence: bool
    sections: list[CitedExcerpt]
    missing_sections: list[str]


@dataclass
class GroundedAnswer:
    query: str
    citations: list[CitedExcerpt]
    manufacturer_facts: list[str]
    interpretation: str
    missing_info_flags: list[str] = field(default_factory=list)


@dataclass
class CircuitProposal:
    brief: str
    functional_requirements: list[str]
    assumptions: list[str]
    candidate_components: list[str]
    verified_pin_table: list[str]
    datasheet_references: list[str]
    validation_checklist: list[str]
    missing_information: list[str]
    approved: bool = False


class EngineeringAssistantService:
    def __init__(self, db: Database):
        self.db = db

    # --------------------------------------------------- Datasheet ingestion
    def ingest_pdf(self, pdf_path: str | Path, title: str | None = None) -> DatasheetReport:
        p = Path(pdf_path)
        if not p.is_file() or p.suffix.lower() != ".pdf":
            raise KESError(f"Valid PDF file required: {p}")
        if p.stat().st_size > MAX_PDF_BYTES:
            raise KESError(f"PDF exceeds size limit ({MAX_PDF_BYTES} bytes): {p.name}")

        try:
            reader = PdfReader(str(p))
            pages_text = [(idx + 1, (page.extract_text() or "").strip()) for idx, page in enumerate(reader.pages)]
        except Exception as exc:  # noqa: BLE001
            raise KESError(f"Could not read PDF {p.name}: {exc}") from exc

        total_chars = sum(len(t) for _, t in pages_text)
        avg_chars = total_chars / max(len(pages_text), 1)
        low_conf = avg_chars < 40  # likely scanned PDF needing OCR

        ds_title = (title or p.stem).strip()
        with self.db.session() as s:
            ds = Datasheet(
                title=ds_title,
                file_path=str(p.resolve()),
                page_count=len(pages_text),
                low_confidence=1 if low_conf else 0,
            )
            s.add(ds)
            s.flush()
            for pnum, txt in pages_text:
                s.add(DatasheetPage(datasheet_id=ds.id, page_number=pnum, content=txt))
            s.flush()
            ds_id = ds.id

        return self.build_datasheet_report(ds_id)

    def list_datasheets(self) -> list[Datasheet]:
        with self.db.session() as s:
            return list(s.execute(select(Datasheet).order_by(Datasheet.id.desc())).scalars().all())

    def build_datasheet_report(self, datasheet_id: int) -> DatasheetReport:
        with self.db.session() as s:
            ds = s.execute(
                select(Datasheet)
                .options(selectinload(Datasheet.pages))
                .where(Datasheet.id == datasheet_id)
            ).scalar_one_or_none()
            if ds is None:
                raise KESError(f"Datasheet {datasheet_id} not found")
            pages = sorted(ds.pages, key=lambda pg: pg.page_number)
            title = ds.title
            low_conf = bool(ds.low_confidence)
            pcount = ds.page_count

        found: list[CitedExcerpt] = []
        missing: list[str] = []
        for sec_name, phrases in SECTION_PATTERNS:
            hit: CitedExcerpt | None = None
            for pg in pages:
                low = pg.content.lower()
                for ph in phrases:
                    pos = low.find(ph)
                    if pos != -1:
                        snippet = re.sub(r"\s+", " ", pg.content[max(0, pos - 40) : pos + 320]).strip()
                        hit = CitedExcerpt(title, pg.page_number, sec_name, snippet)
                        break
                if hit:
                    break
            if hit:
                found.append(hit)
            else:
                missing.append(sec_name)

        return DatasheetReport(
            datasheet_id=datasheet_id,
            title=title,
            page_count=pcount,
            low_confidence=low_conf,
            sections=found,
            missing_sections=missing,
        )

    # -------------------------------------------------------- Grounded Q&A
    def query_datasheets(
        self,
        question: str,
        datasheet_id: int | None = None,
        use_external_llm: bool = False,
        user_consented: bool = False,
        llm_endpoint: str | None = None,
        llm_model: str = "gpt-4o-mini",
    ) -> GroundedAnswer:
        tokens = [t.lower() for t in re.findall(r"[A-Za-z0-9_.-]{2,}", question)]
        if not tokens:
            raise KESError("Enter a specific engineering question or parameter name")

        with self.db.session() as s:
            stmt = select(DatasheetPage, Datasheet.title).join(Datasheet)
            if datasheet_id is not None:
                stmt = stmt.where(Datasheet.id == datasheet_id)
            rows = s.execute(stmt).all()

        scored: list[tuple[int, CitedExcerpt]] = []
        for pg, ds_title in rows:
            low = pg.content.lower()
            score = sum(low.count(tok) for tok in tokens)
            if score > 0:
                first_tok = next(tok for tok in tokens if tok in low)
                pos = low.find(first_tok)
                snippet = re.sub(r"\s+", " ", pg.content[max(0, pos - 60) : pos + 300]).strip()
                scored.append((score, CitedExcerpt(ds_title, pg.page_number, "Matched Passage", snippet)))

        scored.sort(key=lambda x: x[0], reverse=True)
        top = [ex for _, ex in scored[:5]]

        if not top:
            return GroundedAnswer(
                query=question,
                citations=[],
                manufacturer_facts=[],
                interpretation="No matching specification was found in the ingested datasheet(s). KES refuses to guess ratings or pinouts.",
                missing_info_flags=["Requested parameter not located in local datasheets — check original PDF."],
            )

        facts = [f'{ex.citation}: "{ex.verbatim_excerpt}"' for ex in top]
        interp = (
            "Above excerpts are verbatim from the manufacturer datasheet. Verify conditions (temperature, voltage, package) on the cited pages."
        )

        if use_external_llm:
            if not user_consented:
                raise KESError("External AI call blocked: explicit user consent is required before sending text.")
            api_key = os.environ.get("KES_LLM_API_KEY", "")
            endpoint = llm_endpoint or os.environ.get("KES_LLM_ENDPOINT", "")
            if not endpoint:
                raise KESError("Configure KES_LLM_ENDPOINT (and KES_LLM_API_KEY if required) for external LLM calls.")
            interp = self._call_openai_compatible(endpoint, api_key, llm_model, question, facts)

        return GroundedAnswer(query=question, citations=top, manufacturer_facts=facts, interpretation=interp)

    def _call_openai_compatible(
        self, endpoint: str, api_key: str, model: str, question: str, cited_facts: list[str]
    ) -> str:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        prompt = (
            "Answer ONLY from the cited datasheet passages below. Keep every [Title, p. N] citation, "
            "never invent pin numbers or ratings, and state clearly if anything is missing.\n\n"
            + "\n".join(cited_facts)
            + f"\n\nQuestion: {question}"
        )
        resp = requests.post(
            endpoint,
            headers=headers,
            json={"model": model, "messages": [{"role": "user", "content": prompt}], "temperature": 0.0},
            timeout=30,
        )
        resp.raise_for_status()
        return "[AI Interpretation — verify against cited pages] " + resp.json()["choices"][0]["message"]["content"]

    # ------------------------------------------------ ERC/DRC explanation
    def explain_violation(self, code: str, detail: str = "") -> str:
        base = ERC_CAUSE_HINTS.get(
            code,
            "Inspect design rules, net connectivity and courtyard/clearance constraints in KiCad.",
        )
        return f"Rule '{code}': {base}" + (f" Affected: {detail}" if detail else "")

    # ------------------------------------------ Approval-gated proposals
    def generate_circuit_proposal(self, brief: str) -> CircuitProposal:
        if not brief.strip():
            raise KESError("Design brief cannot be empty")
        words = [w.lower() for w in re.findall(r"[A-Za-z0-9_-]{3,}", brief)]

        with self.db.session() as s:
            all_comps = list(s.execute(select(Component)).scalars().all())
            sym_libs = {sl.id: sl.file_path for sl in s.execute(select(SymbolLibrary)).scalars()}

        matched: list[Component] = []
        for c in all_comps:
            hay = f"{c.part_number} {c.manufacturer} {c.description} {c.symbol_name}".lower()
            if any(w in hay for w in words):
                matched.append(c)

        cand_lines: list[str] = []
        pin_lines: list[str] = []
        ds_refs: list[str] = []
        missing: list[str] = []

        for c in matched[:5]:
            cand_lines.append(
                f"{c.part_number} ({c.manufacturer or 'mfr unknown'}) — footprint: {c.footprint_name or 'MISSING'}, status: {c.verified_status}"
            )
            if c.datasheet_path or c.datasheet_url:
                ds_refs.append(f"{c.part_number}: {c.datasheet_path or c.datasheet_url}")
            lib_file = sym_libs.get(c.symbol_library_id) if c.symbol_library_id else None
            if lib_file and Path(lib_file).is_file():
                syms = {s.name: s for s in parse_symbol_library(lib_file)}
                if c.symbol_name in syms:
                    sample_pins = ", ".join(f"{p.number}:{p.name}({p.electrical_type})" for p in syms[c.symbol_name].pins[:8])
                    pin_lines.append(f"{c.part_number} authoritative symbol pins: {sample_pins}")

        if not cand_lines:
            missing.append("No matching components found in local KES library — import verified symbols/datasheets first.")
            pin_lines.append("UNVERIFIED — KES does not fabricate pin numbers when no symbol is in the library.")

        return CircuitProposal(
            brief=brief.strip(),
            functional_requirements=[f"Implement brief: {brief.strip()}", "Provide decoupling, ESD/reverse-polarity review and test points."],
            assumptions=["Ambient 25 C nominal; engineer must confirm input rail transient limits and load current."],
            candidate_components=cand_lines,
            verified_pin_table=pin_lines,
            datasheet_references=ds_refs or ["None linked yet — attach manufacturer PDF datasheets before schematic release."],
            validation_checklist=[
                "Verify every pin number and electrical type against manufacturer datasheet.",
                "Verify regulator thermal dissipation and capacitor voltage/DC-bias derating.",
                "Run KiCad ERC and DRC after schematic/PCB entry and resolve all errors.",
            ],
            missing_information=missing,
            approved=False,
        )

    def save_approved_proposal(self, proposal: CircuitProposal, dest_file: Path) -> Path:
        if not proposal.approved:
            raise KESError("Proposal must be explicitly approved by the engineer before writing to project")
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        body = [
            f"# Engineering Circuit Proposal (Approved for Manual/Assisted Entry)",
            f"\n**Brief:** {proposal.brief}\n",
            "## Candidate Components",
            *[f"- {c}" for c in proposal.candidate_components],
            "\n## Authoritative Pin Definitions",
            *[f"- {p}" for p in proposal.verified_pin_table],
            "\n## Datasheet References",
            *[f"- {d}" for d in proposal.datasheet_references],
            "\n## Mandatory Validation Checklist",
            *[f"- [ ] {v}" for v in proposal.validation_checklist],
        ]
        if proposal.missing_information:
            body += ["\n## Missing Information Flags", *[f"- {m}" for m in proposal.missing_information]]
        dest_file.write_text("\n".join(body) + "\n", encoding="utf-8")
        return dest_file
