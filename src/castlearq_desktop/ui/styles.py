# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

COLOR_BACKGROUND = "#141414"
COLOR_SIDEBAR = "#181818"
COLOR_SURFACE = "#1E1E1E"
COLOR_SURFACE_ALT = "#29292D"
COLOR_BORDER = "#303030"
COLOR_TEXT_PRIMARY = "#F5F5F5"
COLOR_TEXT_SECONDARY = "#A1A1AA"
COLOR_ACCENT = "#468BFF"
COLOR_ACCENT_HOVER = "#77A9FF"
COLOR_ACCENT_PRESSED = "#5B98FF"
COLOR_SELECTED = "#202B3F"
COLOR_STATE_INFO = "#77A9FF"
COLOR_STATE_SUCCESS = "#72D7A3"
COLOR_STATE_WARNING = "#E7B972"
COLOR_STATE_ERROR = "#FDA6A8"

FONT_SIZE_CAPTION = 11
FONT_SIZE_BODY = 14
FONT_SIZE_TITLE = 18
FONT_SIZE_HEADING = 30
SPACING_XS = 4
SPACING_SM = 8
SPACING_MD = 12
SPACING_LG = 16
SPACING_XL = 24
RADIUS_SM = 7
RADIUS_MD = 10
CONTROL_HEIGHT = 36
SIDEBAR_WIDTH = 244
DISABLED_BUTTON_STYLE = (
    f"QPushButton:disabled {{ color: {COLOR_TEXT_SECONDARY}; background-color: {COLOR_SURFACE_ALT}; }}"
)
ASSETS = Path(__file__).resolve().parent.parent / "assets"


def brand_icon(name="castlearq-icon-dark"):
    return QIcon(str(ASSETS / f"{name}.svg"))


def make_font(size, bold=False, mono=False):
    font = QFont()
    if mono:
        font.setFamily("Monospace")
    font.setPointSize(size)
    font.setBold(bold)
    return font


def text_label(text="", role=None, *, wrap=False):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(wrap)
    if role:
        label.setProperty("role", role)
    return label


def action_button(text, role=None):
    button = QPushButton(text)
    if role:
        button.setProperty("role", role)
    return button


def set_tone(widget, tone):
    if widget.property("tone") != tone:
        widget.setProperty("tone", tone)
        widget.style().unpolish(widget)
        widget.style().polish(widget)


def global_stylesheet():
    return f"""
    QWidget {{ color: {COLOR_TEXT_PRIMARY}; font-size: {FONT_SIZE_BODY}px; }}
    QMainWindow, QWidget#workspace, QDialog, QScrollArea, QWidget#homeCanvas {{ background: {COLOR_BACKGROUND}; }}
    QFrame#sidebar, QFrame#topbar {{ background: {COLOR_SIDEBAR}; }}
    QFrame#sidebar {{ border-right: 1px solid {COLOR_BORDER}; }}
    QFrame#topbar {{ border-bottom: 1px solid {COLOR_BORDER}; }}
    QFrame[role="card"] {{ background: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: {RADIUS_MD}px; }}
    QFrame[role="divider"] {{ background: {COLOR_BORDER}; min-height: 1px; max-height: 1px; }}
    QLabel[role="title"] {{ font-size: {FONT_SIZE_HEADING}px; font-weight: 700; }}
    QLabel[role="section"] {{ font-size: {FONT_SIZE_TITLE}px; font-weight: 650; }}
    QLabel[role="value"] {{ font-size: 16px; font-weight: 650; }}
    QLabel[role="brand"] {{ font-size: 19px; font-weight: 750; }}
    QLabel[role="muted"], QLabel[role="caption"], QLabel[role="group"], QLabel[role="eyebrow"] {{ color: {COLOR_TEXT_SECONDARY}; }}
    QLabel[role="caption"] {{ font-size: 12px; }}
    QLabel[role="group"], QLabel[role="eyebrow"] {{ font-size: 11px; font-weight: 650; }}
    QLabel[role="eyebrow"] {{ color: {COLOR_STATE_INFO}; }}
    QLabel[role="badge"] {{ background: {COLOR_SURFACE_ALT}; border-radius: 5px; padding: 4px 7px; font-size: 11px; font-weight: 650; }}
    QLabel[tone="info"] {{ color: {COLOR_STATE_INFO}; }}
    QLabel[tone="success"] {{ color: {COLOR_STATE_SUCCESS}; }}
    QLabel[tone="warning"] {{ color: {COLOR_STATE_WARNING}; }}
    QLabel[tone="error"] {{ color: {COLOR_STATE_ERROR}; }}
    QLabel[role="badge"][tone="info"] {{ background: {COLOR_SELECTED}; }}
    QLabel[role="badge"][tone="success"] {{ background: #1E342A; }}
    QLabel[role="badge"][tone="warning"] {{ background: #332C23; }}
    QLabel[role="badge"][tone="error"] {{ background: #39282A; }}
    QPushButton {{
        background: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: {RADIUS_SM}px;
        padding: 0 12px; min-height: {CONTROL_HEIGHT - 2}px;
    }}
    QPushButton:hover, QComboBox:hover {{ background: {COLOR_SURFACE_ALT}; border-color: {COLOR_ACCENT}; }}
    QPushButton:pressed {{ background: {COLOR_SELECTED}; }}
    QPushButton[role="primary"] {{ background: {COLOR_ACCENT}; color: #101827; font-weight: 650; border-color: {COLOR_ACCENT}; }}
    QPushButton[role="primary"]:hover {{ background: {COLOR_ACCENT_HOVER}; }}
    QPushButton[role="primary"]:pressed {{ background: {COLOR_ACCENT_PRESSED}; }}
    QPushButton[role="link"] {{ color: {COLOR_STATE_INFO}; border-color: transparent; background: transparent; padding: 0 5px; }}
    QPushButton[role="link"]:hover {{ background: {COLOR_SELECTED}; }}
    QPushButton[role="nav"] {{
        color: {COLOR_TEXT_SECONDARY}; background: transparent; border-color: transparent; text-align: left;
        min-height: 38px; padding: 0 10px;
    }}
    QPushButton[role="nav"]:hover {{ background: {COLOR_SURFACE}; color: {COLOR_TEXT_PRIMARY}; }}
    QPushButton[role="nav"]:checked {{ background: {COLOR_SELECTED}; border-color: #304973; color: #DFEAFF; font-weight: 650; }}
    QPushButton:disabled, QComboBox:disabled {{ background: {COLOR_SURFACE_ALT}; color: {COLOR_TEXT_SECONDARY}; border-color: {COLOR_BORDER}; }}
    QPushButton:focus, QLineEdit:focus, QComboBox:focus, QListWidget:focus, QTableWidget:focus, QTextEdit:focus, QPlainTextEdit:focus {{
        border: 1px solid {COLOR_STATE_INFO};
    }}
    QListWidget, QTableWidget, QTextEdit, QPlainTextEdit, QLineEdit, QComboBox {{
        background: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER};
        border-radius: {RADIUS_SM}px; selection-background-color: {COLOR_SELECTED}; selection-color: #DFEAFF;
    }}
    QLineEdit, QTextEdit, QPlainTextEdit, QComboBox {{ padding: 6px 10px; }}
    QLineEdit#hubQuery {{ min-height: 29px; }}
    QLineEdit:disabled {{ background: {COLOR_SURFACE_ALT}; color: {COLOR_TEXT_SECONDARY}; }}
    QListWidget::item {{ padding: 8px 10px; }}
    QListWidget::item:hover, QTableWidget::item:hover {{ background: {COLOR_SURFACE_ALT}; }}
    QListWidget::item:selected, QTableWidget::item:selected {{ background: {COLOR_SELECTED}; color: #DFEAFF; }}
    QListWidget[role="results"]::item {{ border-bottom: 1px solid {COLOR_BORDER}; padding: 8px 12px; }}
    QTableWidget {{ gridline-color: {COLOR_BORDER}; }}
    QTableWidget::item {{ padding: 5px 8px; }}
    QHeaderView::section {{ background: {COLOR_SIDEBAR}; color: {COLOR_TEXT_SECONDARY}; border: none;
                            border-bottom: 1px solid {COLOR_BORDER}; padding: 6px 8px; font-size: 12px; }}
    QGroupBox {{ border: 1px solid {COLOR_BORDER}; border-radius: {RADIUS_MD}px; margin-top: 8px; padding: 8px; }}
    QGroupBox::title {{ color: {COLOR_TEXT_SECONDARY}; }}
    QScrollArea {{ border: none; }}
    QSplitter::handle {{ background: transparent; }}
    QTabWidget::pane {{ border: none; }}
    QProgressBar {{ background: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; border-radius: 5px; text-align: center; }}
    QProgressBar::chunk {{ background: #2252D5; border-radius: 4px; }}
    QToolTip {{ color: {COLOR_TEXT_PRIMARY}; background: {COLOR_SURFACE}; border: 1px solid {COLOR_BORDER}; }}
    """


def apply_app_theme(app_or_widget=None):
    target = app_or_widget or QApplication.instance()
    if target is None:
        return
    if isinstance(target, QApplication):
        target.setStyle("Fusion")
        palette = target.palette()
        for role, color in (
            (QPalette.ColorRole.Window, COLOR_BACKGROUND), (QPalette.ColorRole.Base, COLOR_SURFACE),
            (QPalette.ColorRole.WindowText, COLOR_TEXT_PRIMARY), (QPalette.ColorRole.Text, COLOR_TEXT_PRIMARY),
            (QPalette.ColorRole.Button, COLOR_SURFACE), (QPalette.ColorRole.ButtonText, COLOR_TEXT_PRIMARY),
            (QPalette.ColorRole.Highlight, COLOR_SELECTED), (QPalette.ColorRole.HighlightedText, COLOR_TEXT_PRIMARY),
            (QPalette.ColorRole.PlaceholderText, COLOR_TEXT_SECONDARY),
        ):
            palette.setColor(role, QColor(color))
        target.setPalette(palette)
        if "Inter" in QFontDatabase.families():
            target.setFont(QFont("Inter"))
        target.setWindowIcon(brand_icon())
    target.setStyleSheet(global_stylesheet())


def apply_runtime_style(title_label, value_labels, technical_labels=None, page=None):
    title_label.setFont(make_font(FONT_SIZE_TITLE, bold=True))
    for label in value_labels:
        label.setFont(make_font(FONT_SIZE_BODY, mono=label in (technical_labels or ())))
        label.setWordWrap(True)
    if page is not None:
        page.setStyleSheet(f"background-color: {COLOR_BACKGROUND};")
