"""Dark and light Qt stylesheets (engineering navy/graphite palette, KES v2.3)."""

DARK_QSS = """
QWidget {
    background-color: #141922;
    color: #e6ecf5;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog { background-color: #141922; }
#Sidebar {
    background-color: #0e131b;
    border-right: 1px solid #232c3b;
}
#Sidebar QLabel#BrandTitle {
    font-size: 15px;
    font-weight: 600;
    color: #f2f6fc;
    padding: 12px 14px 4px 14px;
    background: transparent;
}
#Sidebar QLabel#BrandSub {
    font-size: 11px;
    color: #7d8da3;
    padding: 0 14px 8px 14px;
    background: transparent;
}
#Sidebar QPushButton {
    text-align: left;
    padding: 7px 14px 7px 20px;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 0px;
    background-color: transparent;
    color: #b8c4d6;
}
#Sidebar QPushButton:hover {
    background-color: #1a2230;
    color: #ffffff;
}
#Sidebar QPushButton:checked {
    background-color: #1c2838;
    border-left: 3px solid #3b82f6;
    color: #ffffff;
    font-weight: 600;
}
#Sidebar QPushButton#SidebarSectionHeader {
    padding: 6px 12px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.6px;
    color: #7d8da3;
    border-left: none;
}
#Sidebar QPushButton#SidebarSectionHeader:hover {
    background-color: #151c27;
    color: #cbd5e1;
}
#Sidebar QPushButton#SidebarSectionHeader:checked {
    background-color: transparent;
    border-left: none;
    color: #93c5fd;
}
#ProjectBar {
    background-color: #10151f;
    border-bottom: 1px solid #232c3b;
}
#PageTitle {
    font-size: 20px;
    font-weight: 600;
    color: #f4f7fc;
}
#PageSubtitle {
    color: #8b9bb2;
    font-size: 12px;
}
QFrame#Card {
    background-color: #1b2230;
    border: 1px solid #283346;
    border-radius: 8px;
}
QFrame#EmptyStateCard {
    background-color: #172131;
    border: 1px dashed #3b506e;
    border-radius: 8px;
}
QFrame#WorkflowStepper {
    background-color: #171e2b;
    border: 1px solid #283346;
    border-radius: 8px;
}
QPushButton#WorkflowStepBtn {
    background-color: #1f2939;
    border: 1px solid #2c3a4f;
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
    color: #9fb0c7;
}
QPushButton#WorkflowStepBtn[stepState="active"] {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#WorkflowStepBtn[stepState="done"] {
    background-color: #14532d;
    border-color: #166534;
    color: #dcfce7;
}
QPushButton#WorkflowStepBtn[stepState="error"] {
    background-color: #7f1d1d;
    border-color: #991b1b;
    color: #fee2e2;
}
QLabel#WorkflowStepArrow {
    color: #5b6e87;
    background: transparent;
    font-weight: 700;
}
QFrame#AdvancedDrawer {
    background-color: #161c28;
    border: 1px solid #283346;
    border-radius: 6px;
}
QPushButton#AdvancedDrawerToggle {
    text-align: left;
    background-color: transparent;
    border: none;
    padding: 8px 12px;
    color: #93c5fd;
    font-weight: 600;
}
QPushButton#AdvancedDrawerToggle:hover {
    background-color: #1c2434;
}
QLabel#StatusBadge {
    padding: 3px 10px;
    border-radius: 10px;
    font-size: 11px;
    font-weight: 700;
    background-color: #283346;
    color: #e2e8f0;
}
QLabel#StatusBadge[statusVariant="success"] { background-color: #14532d; color: #dcfce7; }
QLabel#StatusBadge[statusVariant="warning"] { background-color: #78350f; color: #fef3c7; }
QLabel#StatusBadge[statusVariant="info"]    { background-color: #1e3a8a; color: #dbeafe; }
QLabel#StatusBadge[statusVariant="error"]   { background-color: #7f1d1d; color: #fee2e2; }
QPushButton {
    background-color: #243044;
    border: 1px solid #33425a;
    border-radius: 5px;
    padding: 6px 14px;
    color: #e6ecf5;
}
QPushButton:hover { background-color: #2e3d56; }
QPushButton:disabled { color: #647184; background-color: #1b2230; }
QPushButton#Primary {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#Primary:hover { background-color: #1d4ed8; }
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit {
    background-color: #0f141d;
    border: 1px solid #2b374b;
    border-radius: 5px;
    padding: 5px 8px;
    color: #e6ecf5;
}
QLineEdit:focus, QComboBox:focus { border-color: #3b82f6; }
QTableWidget, QTreeWidget, QListWidget {
    background-color: #0f141d;
    border: 1px solid #283346;
    border-radius: 5px;
    gridline-color: #202938;
    alternate-background-color: #151c27;
}
QHeaderView::section {
    background-color: #1b2230;
    color: #b8c4d6;
    border: none;
    border-bottom: 1px solid #283346;
    padding: 6px 8px;
    font-weight: 600;
}
QStatusBar {
    background-color: #0e131b;
    border-top: 1px solid #232c3b;
    color: #9fb0c7;
}
QSplitter::handle { background-color: #232c3b; }
"""

LIGHT_QSS = """
QWidget {
    background-color: #f5f7fa;
    color: #1c2430;
    font-family: "Segoe UI", sans-serif;
    font-size: 13px;
}
#Sidebar {
    background-color: #e9edf3;
    border-right: 1px solid #cfd7e3;
}
#Sidebar QLabel#BrandTitle {
    font-size: 15px; font-weight: 600; color: #0f172a;
    padding: 12px 14px 4px 14px; background: transparent;
}
#Sidebar QLabel#BrandSub {
    font-size: 11px; color: #5b6779;
    padding: 0 14px 8px 14px; background: transparent;
}
#Sidebar QPushButton {
    text-align: left; padding: 7px 14px 7px 20px; border: none;
    border-left: 3px solid transparent; border-radius: 0px;
    background: transparent; color: #334155;
}
#Sidebar QPushButton:hover { background-color: #dce3ee; }
#Sidebar QPushButton:checked {
    background-color: #d4e2fa; border-left: 3px solid #2563eb;
    color: #0f172a; font-weight: 600;
}
#Sidebar QPushButton#SidebarSectionHeader {
    padding: 6px 12px; font-size: 11px; font-weight: 700;
    letter-spacing: 0.6px; color: #64748b; border-left: none;
}
#Sidebar QPushButton#SidebarSectionHeader:hover { background-color: #dfe6f0; color: #1e293b; }
#Sidebar QPushButton#SidebarSectionHeader:checked { background: transparent; border-left: none; color: #1d4ed8; }
#ProjectBar {
    background-color: #edf1f7;
    border-bottom: 1px solid #cfd7e3;
}
#PageTitle { font-size: 20px; font-weight: 600; color: #0f172a; }
#PageSubtitle { color: #5b6779; font-size: 12px; }
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #d6dde8;
    border-radius: 8px;
}
QFrame#EmptyStateCard {
    background-color: #eef4ff;
    border: 1px dashed #93c5fd;
    border-radius: 8px;
}
QFrame#WorkflowStepper {
    background-color: #ffffff;
    border: 1px solid #d6dde8;
    border-radius: 8px;
}
QPushButton#WorkflowStepBtn {
    background-color: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 14px;
    padding: 5px 12px;
    font-size: 12px;
    color: #475569;
}
QPushButton#WorkflowStepBtn[stepState="active"] {
    background-color: #2563eb; border-color: #1d4ed8; color: #ffffff; font-weight: 600;
}
QPushButton#WorkflowStepBtn[stepState="done"] {
    background-color: #dcfce7; border-color: #86efac; color: #14532d;
}
QPushButton#WorkflowStepBtn[stepState="error"] {
    background-color: #fee2e2; border-color: #fca5a5; color: #7f1d1d;
}
QLabel#WorkflowStepArrow { color: #94a3b8; background: transparent; font-weight: 700; }
QFrame#AdvancedDrawer {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
}
QPushButton#AdvancedDrawerToggle {
    text-align: left; background: transparent; border: none;
    padding: 8px 12px; color: #1d4ed8; font-weight: 600;
}
QPushButton#AdvancedDrawerToggle:hover { background-color: #eef2f7; }
QLabel#StatusBadge {
    padding: 3px 10px; border-radius: 10px; font-size: 11px; font-weight: 700;
    background-color: #e2e8f0; color: #334155;
}
QLabel#StatusBadge[statusVariant="success"] { background-color: #dcfce7; color: #14532d; }
QLabel#StatusBadge[statusVariant="warning"] { background-color: #fef3c7; color: #78350f; }
QLabel#StatusBadge[statusVariant="info"]    { background-color: #dbeafe; color: #1e3a8a; }
QLabel#StatusBadge[statusVariant="error"]   { background-color: #fee2e2; color: #7f1d1d; }
QPushButton {
    background-color: #ffffff; border: 1px solid #cbd5e1;
    border-radius: 5px; padding: 6px 14px; color: #1e293b;
}
QPushButton:hover { background-color: #eef2f7; }
QPushButton#Primary {
    background-color: #2563eb; border-color: #1d4ed8;
    color: #ffffff; font-weight: 600;
}
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit,
QTableWidget, QTreeWidget, QListWidget {
    background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 5px;
}
QHeaderView::section {
    background-color: #eef2f7; border: none;
    border-bottom: 1px solid #cbd5e1; padding: 6px 8px; font-weight: 600;
}
QStatusBar { background-color: #e9edf3; border-top: 1px solid #cfd7e3; }
"""


def stylesheet_for(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
