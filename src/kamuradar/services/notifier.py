"""Native Linux desktop notifications (libnotify / notify-send + Qt tray callback)."""

from __future__ import annotations

import shutil
import subprocess
from typing import Callable

from kamuradar.core.models import VERDICT_LABELS, JobWithAnalysis


TrayNotifyCallback = Callable[[str, str], None]


class DesktopNotifier:
    """Sends native Linux desktop notifications compatible with KDE Plasma, Hyprland, GNOME, etc."""

    def __init__(self, tray_callback: TrayNotifyCallback | None = None) -> None:
        self.tray_callback = tray_callback
        self._notify_send = shutil.which("notify-send")

    def is_available(self) -> bool:
        return bool(self._notify_send or self.tray_callback)

    def _resolve_icon(self) -> str:
        from pathlib import Path
        import os

        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        candidates = (
            xdg_data / "icons" / "hicolor" / "scalable" / "apps" / "kamuradar.svg",
            Path("/usr/share/icons/hicolor/scalable/apps/kamuradar.svg"),
        )
        for p in candidates:
            if p.exists():
                return str(p)
        return "dialog-information"

    def send(self, title: str, body: str, *, urgency: str = "normal") -> bool:
        """Send a single desktop notification (compatible with cosmic-notifications / libnotify)."""
        if self._notify_send:
            try:
                subprocess.run(
                    [
                        self._notify_send,
                        "--app-name=KamuRadar",
                        f"--urgency={urgency}",
                        f"--icon={self._resolve_icon()}",
                        "--hint=string:desktop-entry:kamuradar",
                        "--expire-time=10000",
                        title,
                        body,
                    ],
                    check=False,
                    timeout=5,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True
            except Exception:
                pass

        if self.tray_callback:
            try:
                self.tray_callback(title, body)
                return True
            except Exception:
                pass
        return False

    def notify_eligible_jobs(self, items: list[JobWithAnalysis]) -> int:
        """Notify the user about newly matched public job postings without spamming."""
        if not items:
            return 0

        if len(items) <= 3:
            sent = 0
            for item in items:
                verdict = item.analysis.verdict if item.analysis else "uygun"
                score = item.analysis.score if item.analysis else 0
                label = VERDICT_LABELS.get(verdict, verdict)
                inst = item.job.institution or item.job.source
                title = f"KamuRadar • {label} (%{score})"
                lines = [f"{inst}", f"{item.job.title}"]
                if item.job.deadline:
                    lines.append(f"Son başvuru: {item.job.deadline}")
                if self.send(title, "\n".join(lines), urgency="normal"):
                    sent += 1
            return sent

        # Batch summary when many jobs match in one scan
        top_lines = []
        for item in items[:4]:
            score = item.analysis.score if item.analysis else 0
            inst = item.job.institution or item.job.title
            top_lines.append(f"• (%{score}) {inst[:55]} — {item.job.title[:60]}")
        remaining = len(items) - 4
        if remaining > 0:
            top_lines.append(f"... ve {remaining} ilan daha.")
        title = f"KamuRadar • {len(items)} Yeni Uygun Kamu İlanı!"
        return len(items) if self.send(title, "\n".join(top_lines), urgency="normal") else 0
