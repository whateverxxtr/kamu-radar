"""Programmatic QIcon generation for KamuRadar window and Linux system tray."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap


def create_app_icon(badge_count: int = 0) -> QIcon:
    """Render a crisp radar icon for window titlebar and system tray (with optional count badge)."""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    # Background circle
    painter.setBrush(QColor("#0f172a"))
    painter.setPen(QPen(QColor("#38bdf8"), 3))
    painter.drawEllipse(4, 4, size - 8, size - 8)

    # Radar rings
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor("#0284c7"), 2))
    painter.drawEllipse(14, 14, size - 28, size - 28)
    painter.drawEllipse(23, 23, size - 46, size - 46)

    # Radar sweep needle
    painter.setPen(QPen(QColor("#22c55e"), 3))
    painter.drawLine(32, 32, 48, 16)

    # Center dot
    painter.setBrush(QColor("#38bdf8"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(28, 28, 8, 8)

    # Target blip
    painter.setBrush(QColor("#22c55e"))
    painter.drawEllipse(43, 14, 7, 7)

    # Optional green notification badge
    if badge_count > 0:
        painter.setBrush(QColor("#22c55e"))
        painter.setPen(QPen(QColor("#052e16"), 2))
        painter.drawEllipse(36, 36, 24, 24)
        painter.setPen(QColor("#ffffff"))
        font = painter.font()
        font.setBold(True)
        font.setPixelSize(13)
        painter.setFont(font)
        label = str(badge_count) if badge_count < 100 else "99"
        painter.drawText(36, 36, 24, 24, Qt.AlignmentFlag.AlignCenter, label)

    painter.end()
    return QIcon(pixmap)
