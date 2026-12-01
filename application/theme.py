"""Dark and light Qt stylesheets (engineering navy/graphite palette)."""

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
    padding: 12px 14px 6px 14px;
    background: transparent;
}
#Sidebar QLabel#BrandSub {
    font-size: 11px;
    color: #7d8da3;
    padding: 0 14px 10px 14px;
    background: transparent;
}
#Sidebar QPushButton {
    text-align: left;
    padding: 8px 14px;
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
    border-radius: 6px;
}
QPushButton {
    background-color: #243044;
    border: 1px solid #33425a;
    border-radius: 4px;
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
    border-radius: 4px;
    padding: 5px 8px;
    color: #e6ecf5;
}
QLineEdit:focus, QComboBox:focus { border-color: #3b82f6; }
QTableWidget, QTreeWidget, QListWidget {
    background-color: #0f141d;
    border: 1px solid #283346;
    border-radius: 4px;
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
    padding: 12px 14px 6px 14px; background: transparent;
}
#Sidebar QLabel#BrandSub {
    font-size: 11px; color: #5b6779;
    padding: 0 14px 10px 14px; background: transparent;
}
#Sidebar QPushButton {
    text-align: left; padding: 8px 14px; border: none;
    border-left: 3px solid transparent; border-radius: 0px;
    background: transparent; color: #334155;
}
#Sidebar QPushButton:hover { background-color: #dce3ee; }
#Sidebar QPushButton:checked {
    background-color: #d4e2fa; border-left: 3px solid #2563eb;
    color: #0f172a; font-weight: 600;
}
#PageTitle { font-size: 20px; font-weight: 600; color: #0f172a; }
#PageSubtitle { color: #5b6779; font-size: 12px; }
QFrame#Card {
    background-color: #ffffff;
    border: 1px solid #d6dde8;
    border-radius: 6px;
}
QPushButton {
    background-color: #ffffff; border: 1px solid #cbd5e1;
    border-radius: 4px; padding: 6px 14px; color: #1e293b;
}
QPushButton:hover { background-color: #eef2f7; }
QPushButton#Primary {
    background-color: #2563eb; border-color: #1d4ed8;
    color: #ffffff; font-weight: 600;
}
QLineEdit, QComboBox, QTextEdit, QPlainTextEdit,
QTableWidget, QTreeWidget, QListWidget {
    background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 4px;
}
QHeaderView::section {
    background-color: #eef2f7; border: none;
    border-bottom: 1px solid #cbd5e1; padding: 6px 8px; font-weight: 600;
}
QStatusBar { background-color: #e9edf3; border-top: 1px solid #cfd7e3; }
"""


def stylesheet_for(theme: str) -> str:
    return LIGHT_QSS if theme == "light" else DARK_QSS
