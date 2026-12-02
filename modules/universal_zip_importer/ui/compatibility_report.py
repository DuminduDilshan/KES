"""Compatibility classification badge & conversion action widget."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from application.ui_helpers import make_card
from modules.universal_zip_importer.models import (
    CompatibilityClass,
    CompatibilityReport,
    ConversionAction,
)

_BADGE_STYLES = {
    CompatibilityClass.FULLY_COMPATIBLE: (
        "background: #14532d; color: #dcfce7; padding: 4px 10px; border-radius: 6px; font-weight: 700;"
    ),
    CompatibilityClass.PARTIALLY_COMPATIBLE: (
        "background: #78350f; color: #fef3c7; padding: 4px 10px; border-radius: 6px; font-weight: 700;"
    ),
    CompatibilityClass.CONVERTIBLE: (
        "background: #1e3a8a; color: #dbeafe; padding: 4px 10px; border-radius: 6px; font-weight: 700;"
    ),
    CompatibilityClass.UNSUPPORTED: (
        "background: #7f1d1d; color: #fee2e2; padding: 4px 10px; border-radius: 6px; font-weight: 700;"
    ),
}


class CompatibilityReportWidget(QWidget):
    """Shows 4-way KiCad compatibility report and triggers optional conversion."""

    convert_requested = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)

        card, lay = make_card("Step 3 — KiCad Compatibility & Conversion Assessment")

        badge_row = QHBoxLayout()
        self.badge_lbl = QLabel("Not analyzed")
        self.badge_lbl.setStyleSheet(
            "background: #334155; color: #f8fafc; padding: 4px 10px; border-radius: 6px; font-weight: 600;"
        )
        self.summary_lbl = QLabel("")
        self.summary_lbl.setWordWrap(True)
        self.summary_lbl.setStyleSheet("background: transparent;")
        self.convert_btn = QPushButton("Convert Legacy Files to Modern KiCad")
        self.convert_btn.setObjectName("Primary")
        self.convert_btn.setVisible(False)
        self.convert_btn.clicked.connect(lambda: self.convert_requested.emit())
        badge_row.addWidget(self.badge_lbl)
        badge_row.addWidget(self.summary_lbl, 1)
        badge_row.addWidget(self.convert_btn)
        lay.addLayout(badge_row)

        self.resources_lbl = QLabel("")
        self.resources_lbl.setWordWrap(True)
        self.resources_lbl.setStyleSheet("background: transparent;")
        lay.addWidget(self.resources_lbl)

        self.details_lbl = QLabel("")
        self.details_lbl.setWordWrap(True)
        self.details_lbl.setStyleSheet("background: transparent; opacity: 0.9;")
        lay.addWidget(self.details_lbl)

        root.addWidget(card)

    def set_report(
        self,
        report: CompatibilityReport | None,
        conversions_ran: list[ConversionAction] | None = None,
    ) -> None:
        if report is None:
            self.badge_lbl.setText("Not analyzed")
            self.badge_lbl.setStyleSheet(
                "background: #334155; color: #f8fafc; padding: 4px 10px; border-radius: 6px; font-weight: 600;"
            )
            self.summary_lbl.setText("")
            self.resources_lbl.setText("")
            self.details_lbl.setText("")
            self.convert_btn.setVisible(False)
            return

        self.badge_lbl.setText(report.classification.value)
        self.badge_lbl.setStyleSheet(_BADGE_STYLES.get(report.classification, ""))
        self.summary_lbl.setText(report.summary)

        flags = [
            f"Symbol: {'Yes' if report.has_symbol else 'No'}",
            f"Footprint: {'Yes' if report.has_footprint else 'No'}",
            f"3D Model: {'Yes' if report.has_model_3d else 'No'}",
            f"Datasheet: {'Yes' if report.has_datasheet else 'No'}",
        ]
        self.resources_lbl.setText(" | ".join(flags))

        lines: list[str] = []
        if report.missing_resources:
            lines.append("Missing resources: " + ", ".join(report.missing_resources))
        if report.available_conversions:
            conv_names = ", ".join(
                f"{c.source_file.name} ({c.source_format.value} -> {c.target_format.value})"
                for c in report.available_conversions
            )
            lines.append(f"Convertible files ready: {conv_names}")
        if conversions_ran:
            done_txt = "; ".join(
                f"{c.source_file.name}: {'OK' if c.ok else 'FAILED (' + c.error + ')'}"
                for c in conversions_ran
            )
            lines.append(f"Conversions executed: {done_txt}")
        if report.unsupported_reasons:
            lines.append("Unsupported format details:\n- " + "\n- ".join(report.unsupported_reasons))
        if report.warnings:
            lines.append("Warnings:\n- " + "\n- ".join(report.warnings))

        self.details_lbl.setText("\n".join(lines) if lines else "All required KiCad resources are ready.")
        self.convert_btn.setVisible(bool(report.available_conversions))
        self.convert_btn.setEnabled(bool(report.available_conversions))
