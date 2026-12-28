"""Modern dark Qt6 stylesheet tailored for Linux desktops (CachyOS / KDE Plasma 6)."""

from __future__ import annotations


DARK_STYLESHEET = """
QMainWindow, QWidget {
    background-color: #11151f;
    color: #e2e8f0;
    font-family: "Inter", "Noto Sans", "Segoe UI", sans-serif;
    font-size: 13px;
}

QTabWidget::pane {
    border: 1px solid #242d40;
    border-radius: 8px;
    background-color: #141926;
    top: -1px;
}

QTabBar::tab {
    background-color: #181f2e;
    color: #94a3b8;
    padding: 9px 18px;
    margin-right: 4px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #1f293d;
    color: #38bdf8;
    border-bottom: 2px solid #38bdf8;
}

QTabBar::tab:hover:!selected {
    background-color: #1d2536;
    color: #e2e8f0;
}

QGroupBox {
    background-color: #171d2b;
    border: 1px solid #263044;
    border-radius: 10px;
    margin-top: 14px;
    padding: 14px 12px 12px 12px;
    font-weight: 600;
    color: #cbd5e1;
}

QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #38bdf8;
}

QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #0e131d;
    border: 1px solid #2a354b;
    border-radius: 6px;
    padding: 6px 9px;
    color: #f1f5f9;
    selection-background-color: #0284c7;
}

QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1px solid #38bdf8;
}

QComboBox::drop-down {
    border: none;
    width: 24px;
}

QComboBox QLineEdit {
    border: none;
    padding: 0;
    background: transparent;
}

QComboBox QAbstractItemView {
    background-color: #151b28;
    border: 1px solid #2e3b55;
    selection-background-color: #0369a1;
    color: #f1f5f9;
}

QListWidget::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #0f1420;
}

QListWidget::indicator:checked {
    background-color: #0284c7;
    border-color: #38bdf8;
}

QPushButton {
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 7px;
    padding: 7px 14px;
    color: #f1f5f9;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #273549;
    border-color: #475569;
}

QPushButton:pressed {
    background-color: #0f172a;
}

QPushButton:disabled {
    background-color: #171d29;
    color: #64748b;
    border-color: #1e2636;
}

QPushButton#primaryBtn {
    background-color: #0284c7;
    border: 1px solid #0ea5e9;
    color: #ffffff;
}

QPushButton#primaryBtn:hover {
    background-color: #0369a1;
}

QPushButton#successBtn {
    background-color: #15803d;
    border: 1px solid #22c55e;
    color: #ffffff;
}

QPushButton#successBtn:hover {
    background-color: #166534;
}

QPushButton#dangerBtn {
    background-color: #991b1b;
    border: 1px solid #dc2626;
    color: #ffffff;
}

QPushButton#dangerBtn:hover {
    background-color: #7f1d1d;
}

QTableWidget {
    background-color: #121722;
    alternate-background-color: #161c2a;
    border: 1px solid #242d40;
    border-radius: 8px;
    gridline-color: #1e2738;
    selection-background-color: #1e3a5f;
    selection-color: #ffffff;
}

QTableWidget::item {
    padding: 6px 8px;
}

QHeaderView::section {
    background-color: #182030;
    color: #94a3b8;
    padding: 8px 8px;
    border: none;
    border-bottom: 1px solid #283349;
    font-weight: 700;
    font-size: 12px;
}

QTextBrowser {
    background-color: #121722;
    border: 1px solid #242d40;
    border-radius: 8px;
    padding: 10px;
}

QScrollBar:vertical {
    background: #10141e;
    width: 10px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #2c3850;
    min-height: 28px;
    border-radius: 5px;
}

QScrollBar::handle:vertical:hover {
    background: #3d4d6e;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}

QCheckBox {
    spacing: 8px;
    color: #e2e8f0;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid #475569;
    background-color: #0f1420;
}

QCheckBox::indicator:checked {
    background-color: #0284c7;
    border-color: #38bdf8;
}

QStatusBar {
    background-color: #0d1119;
    border-top: 1px solid #1e2738;
    color: #94a3b8;
}

QFrame#statCard {
    background-color: #171f2f;
    border: 1px solid #253047;
    border-radius: 8px;
    padding: 4px 10px;
}

QFrame#card {
    background-color: #161c2a;
    border: 1px solid #242d40;
    border-radius: 8px;
}

QCalendarWidget QWidget#qt_calendar_navigationbar {
    background-color: #182030;
    border-bottom: 1px solid #263044;
    padding: 4px;
}

QCalendarWidget QToolButton {
    color: #f1f5f9;
    background-color: #1e293b;
    border: 1px solid #334155;
    border-radius: 6px;
    padding: 4px 10px;
    font-weight: 700;
}

QCalendarWidget QToolButton:hover {
    background-color: #273549;
}

QCalendarWidget QAbstractItemView:enabled {
    background-color: #101520;
    color: #e2e8f0;
    selection-background-color: #0284c7;
    selection-color: #ffffff;
    gridline-color: #1e293b;
}

QCalendarWidget QAbstractItemView:disabled {
    color: #475569;
}

QSplitter::handle {
    background-color: #1f293d;
    width: 3px;
}
"""

VERDICT_COLORS = {
    "uygun": ("#22c55e", "#052e16"),
    "uygun_degil": ("#f87171", "#450a0a"),
    "kontrol_et": ("#38bdf8", "#082f49"),
    "bekliyor": ("#94a3b8", "#1e293b"),
    "kismen_uygun": ("#38bdf8", "#082f49"),
    "belirsiz": ("#38bdf8", "#082f49"),
}
