"""Main KES window: resizable sidebar, module stack and status bar."""

from __future__ import annotations

from PySide6.QtCore import QByteArray, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.theme import stylesheet_for
from application.ui_helpers import PlaceholderModulePage
from modules.ai_assistant.page import AIAssistantPage
from modules.bom_manager.page import BOMManagerPage
from modules.circuit_blocks.page import CircuitBlocksPage
from modules.component_manager.page import ComponentManagerPage
from modules.dashboard.page import DashboardPage
from modules.engineering_calculator.page import EngineeringCalculatorPage
from modules.lcsc_importer.ui.page import LCSCImporterPage
from modules.manufacturing.page import ManufacturingPage
from modules.universal_zip_importer.ui.zip_import_dialog import UniversalZipImporterPage
from modules.mechanical.page import MechanicalPage
from modules.pcb_assistant.page import PCBAssistantPage
from modules.project_dependency_manager.ui.page import PortableExporterPage
from modules.projects.page import ProjectsPage
from modules.reports.page import ReportsPage
from modules.schematic_assistant.page import SchematicAssistantPage
from modules.settings_page.page import SettingsPage


class KESMainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext, extra_pages: dict[str, QWidget] | None = None):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle("KiCad Engineering Suite")
        self.resize(1320, 820)

        self._pages_by_name: dict[str, QWidget] = {}
        self._buttons_by_name: dict[str, QPushButton] = {}
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(190)
        sidebar.setMaximumWidth(300)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(0, 4, 0, 10)
        sb_lay.setSpacing(2)

        brand = QLabel("KiCad Engineering Suite")
        brand.setObjectName("BrandTitle")
        sub = QLabel("KES v2.2")
        sub.setObjectName("BrandSub")
        self.brand_sub = sub
        sb_lay.addWidget(brand)
        sb_lay.addWidget(sub)

        self.nav_filter = QLineEdit()
        self.nav_filter.setPlaceholderText("Filter modules...")
        self.nav_filter.textChanged.connect(self._filter_sidebar)
        filter_wrap = QWidget()
        fw_lay = QVBoxLayout(filter_wrap)
        fw_lay.setContentsMargins(10, 0, 10, 8)
        fw_lay.addWidget(self.nav_filter)
        sb_lay.addWidget(filter_wrap)

        self.pages = QStackedWidget()
        pages_spec = self._build_pages(extra_pages or {})
        for name, widget in pages_spec:
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, m=name: self.open_module(m))
            self._button_group.addButton(btn)
            sb_lay.addWidget(btn)
            self.pages.addWidget(widget)
            self._pages_by_name[name] = widget
            self._buttons_by_name[name] = btn

        sb_lay.addStretch()
        splitter.addWidget(sidebar)
        splitter.addWidget(self.pages)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 1100])
        self.setCentralWidget(splitter)

        # Status bar
        self.project_status = QLabel("Project: none")
        self.kicad_status = QLabel("KiCad: detecting...")
        sb = self.statusBar()
        sb.addPermanentWidget(self.project_status)
        sb.addPermanentWidget(self.kicad_status)

        # Shortcuts
        open_act = QAction("Open Project", self)
        open_act.setShortcut(QKeySequence.StandardKey.Open)
        open_act.triggered.connect(self._pages_by_name["Dashboard"].browse_project)  # type: ignore[attr-defined]
        self.addAction(open_act)

        find_act = QAction("Focus Module Filter", self)
        find_act.setShortcut(QKeySequence("Ctrl+K"))
        find_act.triggered.connect(lambda: self.nav_filter.setFocus())
        self.addAction(find_act)

        # Signals & initial state
        self.ctx.theme_changed.connect(self._apply_theme)
        self.ctx.project_changed.connect(self._on_project_changed)
        self.ctx.kicad_changed.connect(self._on_kicad_changed)
        self.ctx.status_message.connect(lambda msg: self.statusBar().showMessage(msg, 5000))

        self._apply_theme(self.ctx.settings.theme)
        self._restore_geometry()
        self._on_project_changed(self.ctx.current_project)
        self._on_kicad_changed(self.ctx.kicad)
        self.open_module("Dashboard")

    @property
    def module_names(self) -> list[str]:
        return list(self._pages_by_name.keys())

    def _build_pages(self, extra: dict[str, QWidget]) -> list[tuple[str, QWidget]]:
        placeholders = {
            "Components": ("v0.2", "Import, search, preview and register symbol, footprint and 3D libraries."),
            "Circuit Blocks": ("v0.3", "Reusable verified hierarchical schematic blocks with dependency checks."),
            "Schematic Assistant": ("v0.4", "Symbol search, block insertion, annotation assistance and ERC review."),
            "PCB Assistant": ("v0.6", "Board dimension review, unrouted net reports and DRC viewer."),
            "Engineering Calculator": ("v0.5", "Calculators with explicit equations, units, tolerances and assumptions."),
            "BOM Manager": ("v0.7", "Schematic BOM grouping, missing-MPN checks, dated pricing and XLSX/CSV export."),
            "AI Assistant": ("v0.8", "Optional datasheet extraction with page citations and gated proposals."),
            "3D / Mechanical": ("v0.9", "3D model checks, heights and STEP export."),
            "Manufacturing": ("v0.9", "Pre-flight ERC/DRC, Gerbers, drills, positions and release archive."),
            "Reports": ("v0.4+", "History of ERC, DRC, backup and manufacturing validation reports."),
        }
        order = [
            "Dashboard",
            "Projects",
            "Portable Exporter",
            "Components",
            "LCSC Importer",
            "ZIP Importer",
            "Circuit Blocks",
            "Schematic Assistant",
            "PCB Assistant",
            "Engineering Calculator",
            "BOM Manager",
            "AI Assistant",
            "3D / Mechanical",
            "Manufacturing",
            "Reports",
            "Settings",
        ]
        built: list[tuple[str, QWidget]] = []
        for name in order:
            if name in extra:
                built.append((name, extra[name]))
            elif name == "Dashboard":
                built.append((name, DashboardPage(self.ctx, self.open_module)))
            elif name == "Projects":
                built.append((name, ProjectsPage(self.ctx, navigate=self.open_module)))
            elif name == "Portable Exporter":
                built.append((name, PortableExporterPage(self.ctx)))
            elif name == "Components":
                built.append((name, ComponentManagerPage(self.ctx, navigate=self.open_module)))
            elif name == "LCSC Importer":
                built.append((name, LCSCImporterPage(self.ctx)))
            elif name == "ZIP Importer":
                built.append((name, UniversalZipImporterPage(self.ctx)))
            elif name == "Circuit Blocks":
                built.append((name, CircuitBlocksPage(self.ctx)))
            elif name == "Schematic Assistant":
                built.append((name, SchematicAssistantPage(self.ctx, self.open_module)))
            elif name == "PCB Assistant":
                built.append((name, PCBAssistantPage(self.ctx, self.open_module)))
            elif name == "Engineering Calculator":
                built.append((name, EngineeringCalculatorPage(self.ctx)))
            elif name == "BOM Manager":
                built.append((name, BOMManagerPage(self.ctx)))
            elif name == "AI Assistant":
                built.append((name, AIAssistantPage(self.ctx)))
            elif name == "3D / Mechanical":
                built.append((name, MechanicalPage(self.ctx)))
            elif name == "Manufacturing":
                built.append((name, ManufacturingPage(self.ctx)))
            elif name == "Reports":
                built.append((name, ReportsPage(self.ctx)))
            elif name == "Settings":
                built.append((name, SettingsPage(self.ctx)))
            else:
                ms, desc = placeholders[name]
                built.append((name, PlaceholderModulePage(name, ms, desc)))
        return built

    def open_module(self, name: str) -> None:
        widget = self._pages_by_name[name]
        self.pages.setCurrentWidget(widget)
        self._buttons_by_name[name].setChecked(True)

    def _filter_sidebar(self, text: str) -> None:
        q = text.strip().lower()
        for name, btn in self._buttons_by_name.items():
            btn.setVisible(not q or q in name.lower())

    def _apply_theme(self, theme: str) -> None:
        self.setStyleSheet(stylesheet_for(theme))

    def _on_project_changed(self, project) -> None:
        self.project_status.setText(f"Project: {project.name}" if project else "Project: none")

    def _on_kicad_changed(self, inst) -> None:
        self.kicad_status.setText(f"KiCad: {inst.version}" if inst else "KiCad: not found")

    def _restore_geometry(self) -> None:
        raw = self.ctx.settings.window_geometry
        if raw:
            self.restoreGeometry(QByteArray.fromBase64(raw.encode("ascii")))

    def closeEvent(self, event) -> None:  # noqa: N802
        self.ctx.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.ctx.shutdown()
        super().closeEvent(event)
