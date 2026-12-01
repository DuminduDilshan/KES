"""Candidate comparison & user-approved issue resolution dialog (§7)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from core.exceptions import KESError
from database.database import Database
from modules.project_dependency_manager.issue_engine.issue_resolver import (
    approve_dependency_file,
    ignore_issue_with_reason,
    mark_dependency_unused,
)
from modules.project_dependency_manager.models import (
    AnalysisBundle,
    DependencyIssue,
    DependencyItem,
    DependencyKind,
)
from modules.project_dependency_manager.resolvers.footprint_resolver import (
    compare_footprint_candidate,
)


class IssueResolutionDialog(QDialog):
    def __init__(
        self,
        bundle: AnalysisBundle,
        issue: DependencyIssue,
        db: Database | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.bundle = bundle
        self.issue = issue
        self.db = db
        self.dep: DependencyItem | None = next(
            (d for d in bundle.dependencies if d.key == issue.dependency_key), None
        )

        self.setWindowTitle(f"Resolve {issue.issue_id} — {issue.title}")
        self.resize(680, 480)
        lay = QVBoxLayout(self)

        info = QLabel(
            f"<b>{issue.issue_id} [{issue.severity.value}]</b> — {issue.category.value}<br>"
            f"{issue.description}"
        )
        info.setWordWrap(True)
        lay.addWidget(info)

        lay.addWidget(QLabel("Candidate files (pad geometry checked automatically for footprints):"))
        self.cand_list = QListWidget()
        self.cand_list.currentItemChanged.connect(self._on_cand_selected)
        lay.addWidget(self.cand_list, 1)

        frow = QHBoxLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setPlaceholderText("Select a candidate above or browse to a valid file...")
        browse_btn = QPushButton("Locate File...")
        browse_btn.clicked.connect(self._browse)
        frow.addWidget(self.file_edit, 1)
        frow.addWidget(browse_btn)
        lay.addLayout(frow)

        self.override_pads_chk = QCheckBox("Override pad-number mismatch check (only if verified against datasheet)")
        lay.addWidget(self.override_pads_chk)

        lay.addWidget(QLabel("Engineering reason / audit note (required when ignoring):"))
        self.reason_edit = QPlainTextEdit()
        self.reason_edit.setMaximumHeight(70)
        lay.addWidget(self.reason_edit)

        btns = QHBoxLayout()
        approve_btn = QPushButton("Approve Selected File")
        approve_btn.setObjectName("Primary")
        approve_btn.setEnabled(self.dep is not None)
        approve_btn.clicked.connect(self._approve)

        unused_btn = QPushButton("Mark Intentionally Unused")
        unused_btn.clicked.connect(self._mark_unused)

        ignore_btn = QPushButton("Ignore with Reason")
        ignore_btn.clicked.connect(self._ignore)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)

        btns.addWidget(approve_btn)
        btns.addWidget(unused_btn)
        btns.addWidget(ignore_btn)
        btns.addStretch()
        btns.addWidget(cancel_btn)
        lay.addLayout(btns)

        self._populate_candidates()

    def _populate_candidates(self) -> None:
        if self.dep is None:
            return
        for cand in self.dep.candidate_paths:
            note = ""
            if self.dep.kind == DependencyKind.FOOTPRINT and cand.is_file():
                try:
                    cmp = compare_footprint_candidate(self.dep, cand)
                    note = (
                        f"  [pads OK: {cmp.candidate_pad_count}]"
                        if cmp.geometry_compatible
                        else f"  [PAD MISMATCH: missing={cmp.missing_pads}, extra={cmp.extra_pads}]"
                    )
                except KESError:
                    note = "  [parse error]"
            it = QListWidgetItem(f"{cand}{note}")
            it.setData(256, str(cand))
            self.cand_list.addItem(it)

    def _on_cand_selected(self, cur: QListWidgetItem | None, _prev) -> None:
        if cur is not None:
            self.file_edit.setText(cur.data(256))

    def _browse(self) -> None:
        p, _ = QFileDialog.getOpenFileName(
            self,
            "Locate Dependency File",
            "",
            "KiCad & Model Files (*.kicad_sym *.kicad_mod *.step *.stp *.wrl *.pdf);;All Files (*)",
        )
        if p:
            self.file_edit.setText(p)

    def _approve(self) -> None:
        raw = self.file_edit.text().strip()
        if not raw:
            QMessageBox.warning(self, "Select file", "Choose or browse to a valid file first.")
            return
        try:
            approve_dependency_file(
                self.bundle,
                self.issue.issue_id,
                Path(raw),
                reason=self.reason_edit.toPlainText().strip() or "Approved in resolution dialog",
                allow_pad_mismatch=self.override_pads_chk.isChecked(),
                db=self.db,
            )
        except KESError as exc:
            QMessageBox.critical(self, "Validation failed", str(exc))
            return
        self.accept()

    def _mark_unused(self) -> None:
        try:
            mark_dependency_unused(
                self.bundle,
                self.issue.issue_id,
                reason=self.reason_edit.toPlainText().strip() or "Marked intentionally unused",
                db=self.db,
            )
        except KESError as exc:
            QMessageBox.critical(self, "Error", str(exc))
            return
        self.accept()

    def _ignore(self) -> None:
        try:
            ignore_issue_with_reason(
                self.bundle,
                self.issue.issue_id,
                reason=self.reason_edit.toPlainText(),
                db=self.db,
            )
        except KESError as exc:
            QMessageBox.warning(self, "Reason required", str(exc))
            return
        self.accept()
