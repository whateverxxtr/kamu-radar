"""Native Linux desktop notifications (COSMIC / libnotify) + optional ntfy mobile push."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable

import httpx

from kamuradar.core.models import VERDICT_LABELS, JobWithAnalysis


TrayNotifyCallback = Callable[[str, str], None]


class DesktopNotifier:
    """Sends native Linux desktop notifications (COSMIC/KDE/Hyprland/GNOME) and optional ntfy push."""

    def __init__(
        self,
        tray_callback: TrayNotifyCallback | None = None,
        ntfy_url: str = "",
    ) -> None:
        self.tray_callback = tray_callback
        self.ntfy_url = (ntfy_url or "").strip()
        self._notify_send = shutil.which("notify-send")

    def is_available(self) -> bool:
        return bool(self._notify_send or self.tray_callback or self.ntfy_url)

    def _resolve_icon(self) -> str:
        xdg_data = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        candidates = (
            xdg_data / "icons" / "hicolor" / "scalable" / "apps" / "kamuradar.svg",
            Path("/usr/share/icons/hicolor/scalable/apps/kamuradar.svg"),
        )
        for p in candidates:
            if p.exists():
                return str(p)
        return "dialog-information"

    def send(
        self,
        title: str,
        body: str,
        *,
        urgency: str = "normal",
        click_url: str = "",
    ) -> bool:
        """Send desktop notification and optional ntfy mobile push."""
        sent_any = False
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
                sent_any = True
            except Exception:
                pass
        elif self.tray_callback:
            try:
                self.tray_callback(title, body)
                sent_any = True
            except Exception:
                pass

        if self.ntfy_url:
            if self._send_ntfy(title, body, urgency=urgency, click_url=click_url):
                sent_any = True

        return sent_any

    def _send_ntfy(
        self, title: str, body: str, *, urgency: str = "normal", click_url: str = ""
    ) -> bool:
        try:
            prio = "high" if urgency == "critical" else "default"
            headers = {
                "Title": title.encode("ascii", errors="ignore").decode("ascii") or "KamuRadar",
                "Priority": prio,
                "Tags": "loudspeaker",
            }
            if click_url:
                headers["Click"] = click_url
            with httpx.Client(timeout=6.0) as client:
                r = client.post(
                    self.ntfy_url,
                    content=f"{title}\n{body}".encode("utf-8"),
                    headers=headers,
                )
                return r.status_code < 400
        except Exception:
            return False

    def notify_eligible_jobs(self, items: list[JobWithAnalysis]) -> int:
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
                if self.send(title, "\n".join(lines), urgency="normal", click_url=item.job.url):
                    sent += 1
            return sent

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

    def notify_deadline_reminders(
        self, reminders: list[tuple[JobWithAnalysis, int, int]]
    ) -> list[tuple[int, int]]:
        """Send 3-day / 1-day deadline alerts. Returns list of (job_id, threshold) sent."""
        sent_pairs: list[tuple[int, int]] = []
        for item, days_rem, threshold in reminders:
            if item.job.id is None:
                continue
            if days_rem == 0:
                prefix = "BUGÜN SON GÜN!"
                urgency = "critical"
            elif days_rem == 1:
                prefix = "SON 1 GÜN!"
                urgency = "critical"
            else:
                prefix = f"Son {days_rem} Gün!"
                urgency = "normal"

            inst = item.job.institution or item.job.source
            title = f"KamuRadar Hatırlatıcı • {prefix}"
            body = f"{inst}\n{item.job.title}\nSon başvuru: {item.job.deadline or item.job.deadline_iso}"
            if self.send(title, body, urgency=urgency, click_url=item.job.url):
                sent_pairs.append((item.job.id, threshold))
        return sent_pairs
