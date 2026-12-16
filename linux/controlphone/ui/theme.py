"""Theme palettes + Qt stylesheet (mirrors native UI/Theme.cs)."""
from __future__ import annotations
from PySide6.QtGui import QColor, QPalette

COLORS = {
    "dark": {
        "Bg": "#0F1115",
        "Bg2": "#171A21",
        "Bg3": "#1F232C",
        "Line": "#2A2F3B",
        "Text": "#E6E8EE",
        "Muted": "#8A90A2",
        "Accent": "#4F7CFF",
        "AccentSoft": "#334F7CFF",
        "Ok": "#2FBF71",
        "Warn": "#FF9F1C",
        "Bad": "#F25F5C",
        "Hover": "#262B36",
        "Screen": "#000000",
        "SelBrush": "#4F7CFF",
    },
    "light": {
        "Bg": "#F4F6FA",
        "Bg2": "#FFFFFF",
        "Bg3": "#EEF1F6",
        "Line": "#D8DDE7",
        "Text": "#1B1F29",
        "Muted": "#6A7183",
        "Accent": "#3366FF",
        "AccentSoft": "#263366FF",
        "Ok": "#1E9E58",
        "Warn": "#E08600",
        "Bad": "#D93C39",
        "Hover": "#E3E8F2",
        "Screen": "#000000",
        "SelBrush": "#4F7CFF",
    },
}

_current = "dark"


def current() -> str:
    return _current


def color(key: str, theme: str | None = None) -> str:
    t = theme or _current
    return COLORS["light" if t == "light" else "dark"].get(key, "#FF00FF")


def build_qss(theme: str, sel_color: str | None = None) -> str:
    c = COLORS["light" if theme == "light" else "dark"].copy()
    if sel_color:
        c["SelBrush"] = sel_color
    return f"""
    * {{ font-family: "Noto Sans", "Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans", sans-serif; font-size: 12.5px; }}
    QWidget {{ background: {c['Bg']}; color: {c['Text']}; }}
    QDialog, QMessageBox {{ background: {c['Bg2']}; }}
    QWidget#topbar, QWidget#sidebar, QFrame#viewer {{ background: {c['Bg2']}; }}
    QWidget#sidebar {{ border-right: 1px solid {c['Line']}; }}
    QLabel {{ background: transparent; }}
    QLabel#muted {{ color: {c['Muted']}; }}
    QPushButton {{
        background: {c['Bg3']}; color: {c['Text']}; border: 1px solid {c['Line']};
        border-radius: 7px; padding: 3px 8px; min-height: 22px; font-size: 12px;
    }}
    QPushButton:hover {{ border-color: {c['Accent']}; }}
    QPushButton:disabled {{ color: {c['Muted']}; }}
    QPushButton#primary {{ background: {c['Accent']}; border-color: {c['Accent']}; color: #FFFFFF; }}
    QPushButton#danger {{ color: {c['Bad']}; }}
    QPushButton#dangerFill {{ background: {c['Bad']}; border-color: {c['Bad']}; color: #FFFFFF; }}
    QPushButton#ghost {{ background: transparent; border-color: transparent; padding: 3px 6px; }}
    QPushButton#ghost:hover {{ border-color: {c['Line']}; }}
    QPushButton#icon, QPushButton#iconghost {{
        padding: 0; min-width: 30px; max-width: 30px; min-height: 26px; max-height: 26px; font-size: 13px;
    }}
    QPushButton#iconghost {{ background: transparent; border-color: transparent; }}
    QPushButton#iconghost:hover {{ border-color: {c['Line']}; }}
    QPushButton#topbtn {{ padding: 3px 7px; min-height: 22px; font-size: 12px; }}
    QPushButton#topbtnGhost {{ background: transparent; border-color: transparent; padding: 3px 6px; min-height: 22px; font-size: 12px; }}
    QPushButton#topbtnGhost:hover {{ border-color: {c['Line']}; }}
    QPushButton#syncBtn {{ background: transparent; border: none; padding: 2px 5px; min-height: 22px; }}
    QPushButton#syncBtn:hover {{ border: 1px solid {c['Line']}; }}
    QPushButton#compact {{ padding: 1px 6px; min-height: 20px; font-size: 11px; }}
    QPushButton#filterRow {{ text-align: left; background: transparent; border: none; padding: 2px 4px; min-height: 22px; }}
    QLineEdit, QPlainTextEdit, QComboBox, QSpinBox {{
        background: {c['Bg']}; color: {c['Text']}; border: 1px solid {c['Line']};
        border-radius: 7px; padding: 4px 7px; selection-background-color: {c['Accent']};
    }}
    QPlainTextEdit {{ min-height: 30px; }}
    QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border-color: {c['Accent']}; }}
    QComboBox QAbstractItemView {{
        background: {c['Bg2']}; color: {c['Text']}; border: 1px solid {c['Line']};
        selection-background-color: {c['Accent']}; selection-color: #FFFFFF;
    }}
    QComboBox::drop-down {{ border: none; width: 18px; }}
    QComboBox::down-arrow {{
        width: 0; height: 0; border-left: 4px solid transparent; border-right: 4px solid transparent;
        border-top: 5px solid {c['Muted']};
    }}
    QCheckBox {{ background: transparent; spacing: 8px; }}
    QCheckBox::indicator {{
        width: 15px; height: 15px; border-radius: 4px;
        border: 1px solid {c['Muted']}; background: {c['Bg']};
    }}
    QCheckBox::indicator:checked {{ background: {c['Accent']}; border-color: {c['Accent']}; }}
    QSlider::groove:horizontal {{ height: 4px; background: {c['Line']}; border-radius: 2px; }}
    QSlider::sub-page:horizontal {{ background: {c['Accent']}; border-radius: 2px; }}
    QSlider::handle:horizontal {{ width: 14px; margin: -6px 0; border-radius: 7px; background: {c['Accent']}; }}
    QProgressBar {{
        background: {c['Bg']}; border: 1px solid {c['Line']}; border-radius: 5px;
        color: transparent; max-height: 10px;
    }}
    QProgressBar::chunk {{ background: {c['Accent']}; border-radius: 4px; }}
    QScrollArea {{ border: none; background: transparent; }}
    QScrollArea > QWidget > QWidget {{ background: transparent; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
    QScrollBar::handle:vertical {{ background: {c['Line']}; border-radius: 5px; min-height: 24px; }}
    QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
    QScrollBar::handle:horizontal {{ background: {c['Line']}; border-radius: 5px; min-width: 24px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
    QMenu {{ background: {c['Bg3']}; color: {c['Text']}; border: 1px solid {c['Line']}; padding: 4px; }}
    QMenu::item {{ padding: 6px 18px; border-radius: 5px; }}
    QMenu::item:selected {{ background: {c['Hover']}; }}
    QMenu::item:disabled {{ color: {c['Muted']}; }}
    QMenu::separator {{ height: 1px; background: {c['Line']}; margin: 4px 6px; }}
    QToolTip {{ background: {c['Bg3']}; color: {c['Text']}; border: 1px solid {c['Line']}; padding: 5px 8px; }}
    QListWidget {{ background: {c['Bg']}; border: 1px solid {c['Line']}; border-radius: 7px; }}
    QLabel#brand {{ font-size: 15px; font-weight: 700; }}
    QLabel#pill {{ background: {c['Bg3']}; border-radius: 7px; padding: 3px 9px; }}
    QLabel#ok {{ color: {c['Ok']}; }}
    QLabel#warn {{ color: {c['Warn']}; }}
    QLabel#bad {{ color: {c['Bad']}; }}
    QLabel#accent {{ color: {c['Accent']}; }}
    QPushButton#filterRow:hover {{ background: {c['Hover']}; }}
    QFrame#card {{ background: {c['Bg3']}; border: 1px solid {c['Line']}; border-radius: 9px; }}
    QFrame#taskCard, QFrame#taskCardDone, QFrame#taskCardFail {{
        background: {c['Bg2']}; border: 1px solid {c['Line']}; border-radius: 9px;
    }}
    QFrame#taskCardDone {{ border-color: {c['Ok']}; }}
    QFrame#taskCardFail {{ border-color: {c['Bad']}; }}
    QFrame#noteBox {{ background: {c['Bg3']}; border-radius: 7px; }}
    QListWidget QWidget {{ background: transparent; }}
    QLabel#dropHint {{ color: #FFFFFF; font-size: 17px; background: transparent; }}
    QWidget#toastHost {{ background: transparent; }}
    """


def apply_palette(app, theme: str) -> None:
    c = COLORS["light" if theme == "light" else "dark"]
    pal = app.palette()
    pal.setColor(QPalette.Window, QColor(c["Bg"]))
    pal.setColor(QPalette.WindowText, QColor(c["Text"]))
    pal.setColor(QPalette.Base, QColor(c["Bg"]))
    pal.setColor(QPalette.AlternateBase, QColor(c["Bg2"]))
    pal.setColor(QPalette.Text, QColor(c["Text"]))
    pal.setColor(QPalette.Button, QColor(c["Bg3"]))
    pal.setColor(QPalette.ButtonText, QColor(c["Text"]))
    pal.setColor(QPalette.ToolTipBase, QColor(c["Bg3"]))
    pal.setColor(QPalette.ToolTipText, QColor(c["Text"]))
    pal.setColor(QPalette.Highlight, QColor(c["Accent"]))
    pal.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.PlaceholderText, QColor(c["Muted"]))
    app.setPalette(pal)
