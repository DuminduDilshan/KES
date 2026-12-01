"""Circuit Block Manager UI page (spec §9)."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.ui_helpers import make_card, make_page_header
from core.exceptions import KESError
from core.services.circuit_block_service import BlockManifest, CircuitBlockService


class CreateBlockDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save Reusable Circuit Block")
        self.resize(560, 480)
        lay = QVBoxLayout(self)
        form = QFormLayout()

        self.name_edit = QLineEdit()
        self.cat_edit = QLineEdit("Power")
        self.ver_edit = QLineEdit("1.0.0")
        self.app_edit = QLineEdit()
        self.vin_edit = QLineEdit()
        self.vout_edit = QLineEdit()
        self.lim_edit = QLineEdit()

        sch_row = QHBoxLayout()
        self.sch_edit = QLineEdit()
        browse = QPushButton("Browse...")
        browse.clicked.connect(self._pick_sch)
        sch_row.addWidget(self.sch_edit, 1)
        sch_row.addWidget(browse)

        self.desc_edit = QPlainTextEdit()
        self.desc_edit.setMaximumHeight(90)

        form.addRow("Block name:", self.name_edit)
        form.addRow("Category:", self.cat_edit)
        form.addRow("Version:", self.ver_edit)
        form.addRow("Schematic (.kicad_sch):", sch_row)
        form.addRow("Intended application:", self.app_edit)
        form.addRow("Input voltage range:", self.vin_edit)
        form.addRow("Output limits:", self.vout_edit)
        form.addRow("Known limitations:", self.lim_edit)
        form.addRow("Description:", self.desc_edit)
        lay.addLayout(form)

        btns = QHBoxLayout()
        btns.addStretch()
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Create Block Package")
        ok.setObjectName("Primary")
        ok.clicked.connect(self.accept)
        btns.addWidget(cancel)
        btns.addWidget(ok)
        lay.addLayout(btns)

    def _pick_sch(self) -> None:
        p, _ = QFileDialog.getOpenFileName(self, "Select Schematic", "", "KiCad Schematic (*.kicad_sch)")
        if p:
            self.sch_edit.setText(p)


class CircuitBlocksPage(QWidget):
    def __init__(self, ctx: ApplicationContext):
        super().__init__()
        self.ctx = ctx
        self.service = CircuitBlockService(ctx.db)
        self._selected_id: int | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(
            make_page_header(
                "Circuit Block Manager",
                "Store documented circuit blocks and insert them into projects as native KiCad hierarchical sheets.",
            )
        )

        bar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search circuit blocks...")
        self.search_edit.textChanged.connect(self.refresh)
        new_btn = QPushButton("Save Block from Schematic...")
        new_btn.clicked.connect(self._create_block)
        imp_btn = QPushButton("Import Block Folder...")
        imp_btn.clicked.connect(self._import_folder)
        self.insert_btn = QPushButton("Insert into Current Project")
        self.insert_btn.setObjectName("Primary")
        self.insert_btn.setEnabled(False)
        self.insert_btn.clicked.connect(self._insert_block)
        bar.addWidget(self.search_edit, 1)
        bar.addWidget(new_btn)
        bar.addWidget(imp_btn)
        bar.addWidget(self.insert_btn)
        lay.addLayout(bar)

        split = QSplitter(Qt.Orientation.Horizontal)
        lcard, llay = make_card("Registered Circuit Blocks")
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Name", "Category", "Version", "Vin Range", "Status"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._on_select)
        llay.addWidget(self.table)
        split.addWidget(lcard)

        rcard, rlay = make_card("Block Specification & Limits")
        self.detail_box = QPlainTextEdit()
        self.detail_box.setReadOnly(True)
        rlay.addWidget(self.detail_box)
        split.addWidget(rcard)
        split.setSizes([580, 440])
        lay.addWidget(split, 1)

        self.ctx.project_changed.connect(lambda _: self._update_insert_enabled())
        self.refresh()

    def refresh(self) -> None:
        rows = self.service.list_blocks(self.search_edit.text())
        self.table.setRowCount(len(rows))
        for r, b in enumerate(rows):
            vals = [b.name, b.category, b.version, b.input_voltage_range or "(unspecified)", b.verified_status]
            for c, txt in enumerate(vals):
                it = QTableWidgetItem(txt)
                it.setData(Qt.ItemDataRole.UserRole, b.id)
                self.table.setItem(r, c, it)
        self._update_insert_enabled()

    def _on_select(self) -> None:
        items = self.table.selectedItems()
        if not items:
            self._selected_id = None
            self._update_insert_enabled()
            return
        self._selected_id = items[0].data(Qt.ItemDataRole.UserRole)
        b = self.service.get_block(self._selected_id)
        deps = ", ".join(f"{d.dep_type}:{d.identifier}" for d in b.dependencies) or "(none bundled)"
        self.detail_box.setPlainText(
            f"Name:                 {b.name}  (v{b.version})\n"
            f"Category:             {b.category}\n"
            f"Verification:         {b.verified_status}\n"
            f"Intended Application: {b.intended_application or '(unspecified)'}\n"
            f"Input Voltage Range:  {b.input_voltage_range or '(unspecified)'}\n"
            f"Output Limits:        {b.output_limits or '(unspecified)'}\n"
            f"External Connections: {b.external_connections or '(none)'}\n"
            f"Bundled Dependencies: {deps}\n"
            f"Known Limitations:    {b.known_limitations or '(none recorded)'}\n"
            f"Package Directory:    {b.package_dir}\n\n"
            f"{b.description}"
        )
        self._update_insert_enabled()

    def _update_insert_enabled(self) -> None:
        self.insert_btn.setEnabled(self._selected_id is not None and self.ctx.current_project is not None)

    def _create_block(self) -> None:
        dlg = CreateBlockDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            manifest = BlockManifest(
                slug=dlg.name_edit.text(),
                name=dlg.name_edit.text().strip() or "Unnamed Block",
                version=dlg.ver_edit.text().strip() or "1.0.0",
                category=dlg.cat_edit.text().strip() or "General",
                description=dlg.desc_edit.toPlainText().strip(),
                intended_application=dlg.app_edit.text().strip(),
                input_voltage_range=dlg.vin_edit.text().strip(),
                output_limits=dlg.vout_edit.text().strip(),
                known_limitations=dlg.lim_edit.text().strip(),
            )
            self.service.create_block_package(manifest, Path(dlg.sch_edit.text().strip()))
        except KESError as exc:
            QMessageBox.critical(self, "Could not create block", str(exc))
            return
        self.refresh()

    def _import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Select Circuit Block Package Folder", "")
        if not folder:
            return
        try:
            self.service.import_block_folder(Path(folder))
        except KESError as exc:
            QMessageBox.critical(self, "Import failed", str(exc))
            return
        self.refresh()

    def _insert_block(self) -> None:
        if self._selected_id is None or self.ctx.current_project is None:
            return
        b = self.service.get_block(self._selected_id)
        name, ok = QInputDialog.getText(self, "Insert Circuit Block", "Hierarchical sheet name:", text=b.name)
        if not ok or not name.strip():
            return
        cli = None
        if self.ctx.kicad:
            try:
                cli = self.ctx.cli()
            except KESError:
                cli = None
        try:
            rep = self.service.insert_into_project(b.id, self.ctx.current_project, name.strip(), cli=cli)
        except KESError as exc:
            QMessageBox.critical(self, "Insertion failed", str(exc))
            return

        erc_txt = ""
        if rep.erc_after is not None:
            b_txt = f"{rep.erc_before.error_count}E/{rep.erc_before.warning_count}W" if rep.erc_before else "n/a"
            erc_txt = f"\nERC before -> after: {b_txt} -> {rep.erc_after.error_count}E/{rep.erc_after.warning_count}W"
        ren = ", ".join(f"{k}->{v}" for k, v in rep.renamed_references.items()) or "none"
        QMessageBox.information(
            self,
            "Circuit block inserted",
            f"Inserted '{rep.sheet_name}' ({rep.sheet_file.name})\n"
            f"Backup: {rep.backup_zip.name}\n"
            f"Renamed conflicting refs: {ren}{erc_txt}",
        )
        self.ctx.project_changed.emit(self.ctx.current_project)
