"""Main KES window: grouped collapsible sidebar, persistent project bar, module stack & status bar."""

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
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from application.application_context import ApplicationContext
from application.theme import stylesheet_for
from application.ui_components import CommandPaletteDialog, ProjectContextBar, SidebarSection
from application.ui_helpers import PlaceholderModulePage
from modules.ai_assistant.page import AIAssistantPage
from modules.bom_manager.page import BOMManagerPage
from modules.circuit_blocks.page import CircuitBlocksPage
from modules.component_hub.page import AddComponentHubPage
from modules.component_manager.page import ComponentManagerPage
from modules.dashboard.page import DashboardPage
from modules.engineering_calculator.page import EngineeringCalculatorPage
from modules.lcsc_importer.ui.page import LCSCImporterPage
from modules.manufacturing.page import ManufacturingPage
from modules.mechanical.page import MechanicalPage
from modules.pcb_assistant.page import PCBAssistantPage
from modules.project_dependency_manager.ui.page import PortableExporterPage
from modules.projects.page import ProjectsPage
from modules.reports.page import ReportsPage
from modules.schematic_assistant.page import SchematicAssistantPage
from modules.settings_page.page import SettingsPage
from modules.universal_zip_importer.ui.zip_import_dialog import UniversalZipImporterPage

SIDEBAR_GROUPS: list[tuple[str, list[str]]] = [
    ("Setup", ["Dashboard", "Projects"]),
    ("Libraries & Parts", ["Add Component", "Components", "LCSC Importer", "ZIP Importer", "Circuit Blocks"]),
    ("Design & Review", ["Schematic Assistant", "PCB Assistant", "3D / Mechanical", "Engineering Calculator"]),
    ("Build & Release", ["BOM Manager", "Manufacturing", "Portable Exporter"]),
    ("Utilities", ["AI Assistant", "Reports", "Settings"]),
]


class KESMainWindow(QMainWindow):
    def __init__(self, ctx: ApplicationContext, extra_pages: dict[str, QWidget] | None = None):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle("KiCad Engineering Suite")
        self.resize(1340, 840)

        self._pages_by_name: dict[str, QWidget] = {}
        self._buttons_by_name: dict[str, QPushButton] = {}
        self._sections: list[SidebarSection] = []
        self._button_group = QButtonGroup(self)
        self._button_group.setExclusive(True)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        # Sidebar container with grouped collapsible workflow sections
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setMinimumWidth(205)
        sidebar.setMaximumWidth(310)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(0, 4, 0, 8)
        sb_lay.setSpacing(2)

        brand = QLabel("KiCad Engineering Suite")
        brand.setObjectName("BrandTitle")
        sub = QLabel("KES v2.4")
        sub.setObjectName("BrandSub")
        self.brand_sub = sub
        sb_lay.addWidget(brand)
        sb_lay.addWidget(sub)

        self.nav_filter = QLineEdit()
        self.nav_filter.setPlaceholderText("Filter modules (Ctrl+K)...")
        self.nav_filter.textChanged.connect(self._filter_sidebar)
        filter_wrap = QWidget()
        fw_lay = QVBoxLayout(filter_wrap)
        fw_lay.setContentsMargins(10, 0, 10, 6)
        fw_lay.addWidget(self.nav_filter)
        sb_lay.addWidget(filter_wrap)

        nav_scroll = QScrollArea()
        nav_scroll.setWidgetResizable(True)
        nav_scroll.setFrameShape(QFrame.Shape.NoFrame)
        nav_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        nav_host = QWidget()
        nav_host.setObjectName("Sidebar")
        nav_lay = QVBoxLayout(nav_host)
        nav_lay.setContentsMargins(0, 0, 0, 6)
        nav_lay.setSpacing(2)

        self.pages = QStackedWidget()
        pages_spec = dict(self._build_pages(extra_pages or {}))
        assigned: set[str] = set()

        for group_title, member_names in SIDEBAR_GROUPS:
            sec = SidebarSection(group_title, expanded=True)
            for name in member_names:
                widget = pages_spec.get(name)
                if widget is None:
                    continue
                assigned.add(name)
                btn = QPushButton(name)
                btn.setCheckable(True)
                btn.clicked.connect(lambda _checked=False, m=name: self.open_module(m))
                self._button_group.addButton(btn)
                sec.add_button(name, btn)
                self.pages.addWidget(widget)
                self._pages_by_name[name] = widget
                self._buttons_by_name[name] = btn
            self._sections.append(sec)
            nav_lay.addWidget(sec)

        # Fallback for any extra/custom module not explicitly listed in SIDEBAR_GROUPS
        for name, widget in pages_spec.items():
            if name in assigned:
                continue
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.clicked.connect(lambda _checked=False, m=name: self.open_module(m))
            self._button_group.addButton(btn)
            nav_lay.addWidget(btn)
            self.pages.addWidget(widget)
            self._pages_by_name[name] = widget
            self._buttons_by_name[name] = btn

        nav_lay.addStretch()
        nav_scroll.setWidget(nav_host)
        sb_lay.addWidget(nav_scroll, 1)

        # Right workspace pane: persistent ProjectContextBar + stacked module views
        right_pane = QWidget()
        right_lay = QVBoxLayout(right_pane)
        right_lay.setContentsMargins(0, 0, 0, 0)
        right_lay.setSpacing(0)
        self.project_bar = ProjectContextBar(self.ctx, self.open_module)
        self.project_bar.open_project_requested.connect(
            lambda: self._pages_by_name["Dashboard"].browse_project()  # type: ignore[attr-defined]
        )
        right_lay.addWidget(self.project_bar)
        right_lay.addWidget(self.pages, 1)

        splitter.addWidget(sidebar)
        splitter.addWidget(right_pane)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([230, 1110])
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

        find_act = QAction("Open Command Palette", self)
        find_act.setShortcut(QKeySequence("Ctrl+K"))
        find_act.triggered.connect(self.open_command_palette)
        self.addAction(find_act)

        # Signals & initial state
        self.ctx.theme_changed.connect(self._apply_theme)
        self.ctx.project_changed.connect(self._on_project_changed)
        self.ctx.kicad_changed.connect(self._on_kicad_changed)
        self.ctx.status_message.connect(lambda msg: self.statusBar().showMessage(msg, 5000))
        self.ctx.status_message.connect(lambda _msg: self.project_bar.refresh_state())

        self._apply_theme(self.ctx.settings.theme)
        self._restore_geometry()
        self._on_project_changed(self.ctx.current_project)
        self._on_kicad_changed(self.ctx.kicad)
        self.open_module("Dashboard")

    @property
    def module_names(self) -> list[str]:
        return list(self._pages_by_name.keys())

    def _build_pages(self, extra: dict[str, QWidget]) -> list[tuple[str, QWidget]]:
        order = [name for _, names in SIDEBAR_GROUPS for name in names]
        built: list[tuple[str, QWidget]] = []
        for name in order:
            if name in extra:
                built.append((name, extra[name]))
            elif name == "Dashboard":
                built.append((name, DashboardPage(self.ctx, self.open_module)))
            elif name == "Projects":
                built.append((name, ProjectsPage(self.ctx, navigate=self.open_module)))
            elif name == "Add Component":
                built.append((name, AddComponentHubPage(self.ctx, navigate=self.open_module)))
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
                built.append((name, PlaceholderModulePage(name, "v2.3", "")))
        return built

    def open_command_palette(self) -> None:
        entries: list[tuple[str, str, object]] = [
            ("Module", name, lambda m=name: self.open_module(m)) for name in self.module_names
        ]
        entries.extend(
            [
                ("Action", "Open KiCad Project...", self._pages_by_name["Dashboard"].browse_project),  # type: ignore[attr-defined]
                ("Action", "Quick Backup Active Project", self.project_bar._quick_backup),
                ("Action", "Open Active Project in KiCad", self.project_bar._open_in_kicad),
                ("Action", "Toggle Dark / Light Theme", self.project_bar._toggle_theme),
                ("Action", "Re-detect KiCad 10 CLI", self.ctx.refresh_kicad),
            ]
        )
        for p in self.ctx.settings.recent_projects:
            entries.append(("Recent", p, lambda rp=p: self.ctx.open_project(rp)))
        dlg = CommandPaletteDialog(entries, parent=self)  # type: ignore[arg-type]
        dlg.exec()

    def open_module(self, name: str) -> None:
        widget = self._pages_by_name[name]
        self.pages.setCurrentWidget(widget)
        self._buttons_by_name[name].setChecked(True)
        for sec in self._sections:
            if sec.contains_module(name):
                sec.set_expanded(True, user_initiated=False)

    def _filter_sidebar(self, text: str) -> None:
        for sec in self._sections:
            sec.apply_filter(text)

    def _apply_theme(self, theme: str) -> None:
        self.setStyleSheet(stylesheet_for(theme))
        self.project_bar.refresh_state()

    def _on_project_changed(self, project) -> None:
        self.project_status.setText(f"Project: {project.name}" if project else "Project: none")
        self.project_bar.refresh_state()

    def _on_kicad_changed(self, inst) -> None:
        self.kicad_status.setText(f"KiCad: {inst.version}" if inst else "KiCad: not found")
        self.project_bar.refresh_state()

    def _restore_geometry(self) -> None:
        raw = self.ctx.settings.window_geometry
        if raw:
            self.restoreGeometry(QByteArray.fromBase64(raw.encode("ascii")))

    def closeEvent(self, event) -> None:  # noqa: N802
        self.ctx.settings.window_geometry = bytes(self.saveGeometry().toBase64()).decode("ascii")
        self.ctx.shutdown()
        super().closeEvent(event)
