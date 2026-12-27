"""System tray icon controller for background operation on Linux desktops."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from kamuradar.gui.icons import create_app_icon


class TrayController(QObject):
    show_requested = Signal()
    scan_requested = Signal()
    quit_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.tray: QSystemTrayIcon | None = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return

        self.tray = QSystemTrayIcon(create_app_icon(), self)
        self.tray.setToolTip("KamuRadar — Kamu İlanları Takipçisi")

        menu = QMenu()
        act_show = QAction("KamuRadar'ı Aç", menu)
        act_show.triggered.connect(self.show_requested.emit)
        menu.addAction(act_show)

        act_scan = QAction("Şimdi İlanları Tara", menu)
        act_scan.triggered.connect(self.scan_requested.emit)
        menu.addAction(act_scan)

        menu.addSeparator()

        act_quit = QAction("Çıkış", menu)
        act_quit.triggered.connect(self.quit_requested.emit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_activated)
        self.tray.show()

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.show_requested.emit()

    def update_badge(self, eligible_count: int) -> None:
        if self.tray:
            self.tray.setIcon(create_app_icon(eligible_count))
            self.tray.setToolTip(
                f"KamuRadar — {eligible_count} uygun kamu ilanı"
                if eligible_count > 0
                else "KamuRadar — Kamu İlanları Takipçisi"
            )

    def notify(self, title: str, message: str) -> None:
        if self.tray:
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 8000)

    def hide(self) -> None:
        if self.tray:
            self.tray.hide()
