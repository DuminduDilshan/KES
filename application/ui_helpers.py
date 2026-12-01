"""Shared small UI building blocks."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget


def make_page_header(title: str, subtitle: str = "") -> QWidget:
    box = QWidget()
    lay = QVBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 8)
    lay.setSpacing(2)
    lbl = QLabel(title)
    lbl.setObjectName("PageTitle")
    lay.addWidget(lbl)
    if subtitle:
        sub = QLabel(subtitle)
        sub.setObjectName("PageSubtitle")
        sub.setWordWrap(True)
        lay.addWidget(sub)
    return box


def make_card(title: str | None = None) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    lay = QVBoxLayout(card)
    lay.setContentsMargins(14, 12, 14, 12)
    lay.setSpacing(8)
    if title:
        hdr = QLabel(title)
        hdr.setStyleSheet("font-weight: 600; font-size: 14px; background: transparent;")
        lay.addWidget(hdr)
    return card, lay


class PlaceholderModulePage(QWidget):
    """Shown for modules planned for later milestones."""

    def __init__(self, title: str, milestone: str, summary: str):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 20, 24, 20)
        lay.addWidget(make_page_header(title, f"Target milestone: {milestone}"))
        card, card_lay = make_card("Planned capabilities")
        body = QLabel(summary)
        body.setWordWrap(True)
        body.setStyleSheet("background: transparent;")
        card_lay.addWidget(body)
        lay.addWidget(card)
        lay.addStretch()
