"""Native Linux desktop notifications (COSMIC / libnotify) + ntfy, Telegram Bot & Discord Webhook."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
from typing import Callable

import httpx

from kamuradar.core.models import (
    FOLLOWUP_ALERT_LABELS,
    FollowupAlert,
    JobWithAnalysis,
)


TrayNotifyCallback = Callable[[str, str], None]


class DesktopNotifier:
    """Sends native Linux desktop notifications (COSMIC/KDE/Hyprland/GNOME) + ntfy/Telegram/Discord."""

    def __init__(
        self,
        tray_callback: TrayNotifyCallback | None = None,
        ntfy_url: str = "",
        telegram_bot_token: str = "",
        telegram_chat_id: str = "",
        discord_webhook_url: str = "",
    ) -> None:
        self.tray_callback = tray_callback
        self.ntfy_url = (ntfy_url or "").strip()
        self.telegram_bot_token = (telegram_bot_token or "").strip()
        self.telegram_chat_id = (telegram_chat_id or "").strip()
        self.discord_webhook_url = (discord_webhook_url or "").strip()
        self._notify_send = shutil.which("notify-send")

    @property
    def has_telegram(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def has_discord(self) -> bool:
        return bool(self.discord_webhook_url)

    def is_available(self) -> bool:
        return bool(
            self._notify_send
            or self.tray_callback
            or self.ntfy_url
            or self.has_telegram
            or self.has_discord
        )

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

    def send_with_report(
        self,
        title: str,
        body: str,
        *,
        urgency: str = "normal",
        click_url: str = "",
    ) -> dict[str, bool]:
        """Send across all configured channels and return per-channel delivery results."""
        results: dict[str, bool] = {}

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
                results["Masaüstü (notify-send)"] = True
            except Exception:
                results["Masaüstü (notify-send)"] = False
        elif self.tray_callback:
            try:
                self.tray_callback(title, body)
                results["Sistem Tepsisi"] = True
            except Exception:
                results["Sistem Tepsisi"] = False

        if self.ntfy_url:
            results["ntfy"] = self._send_ntfy(title, body, urgency=urgency, click_url=click_url)

        if self.has_telegram:
            results["Telegram"] = self._send_telegram(title, body, click_url=click_url)

        if self.has_discord:
            results["Discord"] = self._send_discord(
                title, body, urgency=urgency, click_url=click_url
            )

        return results

    def send(
        self,
        title: str,
        body: str,
        *,
        urgency: str = "normal",
        click_url: str = "",
    ) -> bool:
        """Send desktop notification and any configured remote push channels."""
        report = self.send_with_report(title, body, urgency=urgency, click_url=click_url)
        return any(report.values())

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

    def _send_telegram(self, title: str, body: str, *, click_url: str = "") -> bool:
        try:
            api_url = f"https://api.telegram.org/bot{self.telegram_bot_token}/sendMessage"
            esc = lambda s: (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            text_parts = [f"<b>{esc(title)}</b>", esc(body)]
            if click_url:
                text_parts.append(f'<a href="{esc(click_url)}">Resmi İlanı Aç</a>')
            payload = {
                "chat_id": self.telegram_chat_id,
                "text": "\n\n".join(text_parts),
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            with httpx.Client(timeout=8.0) as client:
                r = client.post(api_url, json=payload)
                return r.status_code < 400
        except Exception:
            return False

    def _send_discord(
        self, title: str, body: str, *, urgency: str = "normal", click_url: str = ""
    ) -> bool:
        try:
            color = 0xEF4444 if urgency == "critical" else 0x10B981
            embed: dict[str, object] = {
                "title": title[:250],
                "description": body[:3800],
                "color": color,
                "footer": {"text": "KamuRadar • Kamu İlan Takip"},
            }
            if click_url:
                embed["url"] = click_url
            payload = {
                "username": "KamuRadar",
                "embeds": [embed],
            }
            with httpx.Client(timeout=8.0) as client:
                r = client.post(self.discord_webhook_url, json=payload)
                return r.status_code < 400
        except Exception:
            return False

    @staticmethod
    def _format_badges_line(item: JobWithAnalysis) -> str:
        if not item.analysis:
            return ""
        parts: list[str] = []
        if item.analysis.interview_status == "yok":
            parts.append("Mülakatsız")
        elif item.analysis.interview_status == "var":
            parts.append("Mülakatlı")
        if item.analysis.quota_count:
            parts.append(f"Kontenjan: {item.analysis.quota_count}")
        if item.analysis.salary_or_contract:
            parts.append(item.analysis.salary_or_contract)
        if item.analysis.application_channel:
            parts.append(item.analysis.application_channel)
        return " • ".join(parts)

    def notify_eligible_jobs(self, items: list[JobWithAnalysis]) -> int:
        if not items:
            return 0

        if len(items) <= 3:
            sent = 0
            for item in items:
                inst = item.job.institution or item.job.source
                title = "KamuRadar • BAŞVURABİLİRSİN"
                lines = [f"{inst}", f"{item.job.title}"]
                if item.analysis and item.analysis.matched_positions:
                    lines.append(f"Pozisyon: {', '.join(item.analysis.matched_positions[:2])}")
                badges_line = self._format_badges_line(item)
                if badges_line:
                    lines.append(badges_line)
                if item.job.deadline:
                    lines.append(f"Son başvuru: {item.job.deadline}")
                if self.send(title, "\n".join(lines), urgency="normal", click_url=item.job.url):
                    sent += 1
            return sent

        top_lines = []
        for item in items[:4]:
            inst = item.job.institution or item.job.title
            badge = ""
            if item.analysis and item.analysis.interview_status == "yok":
                badge = " [Mülakatsız]"
            top_lines.append(f"• {inst[:55]} — {item.job.title[:60]}{badge}")
        remaining = len(items) - 4
        if remaining > 0:
            top_lines.append(f"... ve {remaining} ilan daha.")
        title = f"KamuRadar • Başvurabileceğin {len(items)} Yeni Kamu İlanı!"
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

    def notify_followup_alerts(self, alerts: list[FollowupAlert]) -> list[int]:
        """Notify user about ek süre, düzeltme, iptal, mülakat, or sonuç notices for tracked jobs."""
        sent_ids: list[int] = []
        for alert in alerts:
            if alert.id is None:
                continue
            label = FOLLOWUP_ALERT_LABELS.get(alert.alert_type, "Güncelleme Duyurusu")
            urgency = "critical" if alert.alert_type in ("iptal", "mulakat", "sonuc", "evrak") else "normal"
            title = f"KamuRadar Takip • {label}"
            lines = []
            if alert.job_institution or alert.job_title:
                lines.append(f"Takip ettiğin ilan: {alert.job_institution} — {alert.job_title[:80]}")
            lines.append(f"Yeni duyuru: {alert.title}")
            if self.send(title, "\n".join(lines), urgency=urgency, click_url=alert.url):
                sent_ids.append(alert.id)
        return sent_ids
