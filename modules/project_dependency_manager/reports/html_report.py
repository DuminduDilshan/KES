"""Self-contained HTML dependency & portability report generator (§9)."""

from __future__ import annotations

import html
from pathlib import Path

from modules.project_dependency_manager.models import (
    AnalysisBundle,
    ExportConfig,
    PortabilityStatus,
    ValidationCheck,
)


def write_html_report(
    reports_dir: Path,
    bundle: AnalysisBundle,
    config: ExportConfig,
    status: PortabilityStatus,
    checks: list[ValidationCheck],
) -> Path:
    reports_dir.mkdir(parents=True, exist_ok=True)
    esc = html.escape

    dep_rows = "\n".join(
        f"<tr><td>{esc(d.kind.value)}</td><td><code>{esc(d.identifier)}</code></td>"
        f"<td>{esc(', '.join(d.referencing_refs))}</td><td>{esc(d.state.value)}</td>"
        f"<td><code>{esc(d.export_rel_path or '—')}</code></td><td><code>{esc(d.sha256[:12] if d.sha256 else '—')}</code></td></tr>"
        for d in bundle.dependencies
    )
    iss_rows = "\n".join(
        f"<tr><td><code>{esc(i.issue_id)}</code></td><td>{esc(i.severity.value)}</td>"
        f"<td>{esc(i.category.value)}</td><td>{esc(i.status)}</td>"
        f"<td>{esc(i.title)}</td><td>{esc(i.description)}</td></tr>"
        for i in bundle.issues
    )
    chk_rows = "\n".join(
        f"<tr><td>{esc(c.name)}</td><td><strong>{esc(c.state.value)}</strong></td><td>{esc(c.details)}</td></tr>"
        for c in checks
    )

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>KES Dependency &amp; Portability Report — {esc(bundle.discovered.project_name)}</title>
<style>
  body {{ font-family: "Segoe UI", system-ui, sans-serif; margin: 28px; background: #0f172a; color: #e2e8f0; }}
  h1, h2 {{ color: #f8fafc; }}
  .badge {{ display: inline-block; padding: 4px 10px; border-radius: 4px; background: #1e3a8a; color: #fff; font-weight: 600; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0 26px 0; background: #1e293b; }}
  th, td {{ border: 1px solid #334155; padding: 8px 10px; text-align: left; font-size: 13px; }}
  th {{ background: #0f172a; color: #cbd5e1; }}
  code {{ color: #93c5fd; }}
</style>
</head>
<body>
  <h1>KES Dependency &amp; Portability Report — {esc(bundle.discovered.project_name)}</h1>
  <p>
    <span class="badge">{esc(status.value)}</span>
    &nbsp; Mode: <code>{esc(config.mode.value)}</code>
    &nbsp; | &nbsp; KiCad Version: <code>{esc(bundle.kicad_version or 'not detected')}</code>
  </p>

  <h2>Validation Checks</h2>
  <table>
    <thead><tr><th>Check</th><th>State</th><th>Details</th></tr></thead>
    <tbody>{chk_rows}</tbody>
  </table>

  <h2>Dependencies ({len(bundle.dependencies)})</h2>
  <table>
    <thead><tr><th>Type</th><th>Identifier</th><th>References</th><th>Status</th><th>Export Path</th><th>SHA-256</th></tr></thead>
    <tbody>{dep_rows}</tbody>
  </table>

  <h2>Issues ({len(bundle.issues)})</h2>
  <table>
    <thead><tr><th>ID</th><th>Severity</th><th>Category</th><th>Status</th><th>Title</th><th>Description</th></tr></thead>
    <tbody>{iss_rows}</tbody>
  </table>
</body>
</html>
"""
    out = reports_dir / "dependency_report.html"
    out.write_text(doc, encoding="utf-8")
    return out
