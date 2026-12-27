"""Manage systemd --user timer for background headless KamuRadar scans on Linux."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys


SERVICE_NAME = "kamuradar-scan.service"
TIMER_NAME = "kamuradar-scan.timer"


def get_systemd_user_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "systemd" / "user"


def resolve_kamuradar_exec() -> str:
    found = shutil.which("kamuradar")
    if found:
        return f"{found} scan"
    return f"{sys.executable} -m kamuradar scan"


def render_service_unit() -> str:
    exec_cmd = resolve_kamuradar_exec()
    return f"""[Unit]
Description=KamuRadar - Kamu İlanları Arka Plan Taraması ve Ollama Analizi
After=network-online.target ollama.service
Wants=network-online.target

[Service]
Type=oneshot
ExecStart={exec_cmd}
Environment=PYTHONUNBUFFERED=1
"""


def render_timer_unit(interval_minutes: int = 60) -> str:
    mins = max(10, int(interval_minutes))
    return f"""[Unit]
Description=KamuRadar Periyodik Kamu İlanı Tarama Zamanlayıcısı

[Timer]
OnBootSec=3min
OnUnitActiveSec={mins}min
Persistent=true

[Install]
WantedBy=timers.target
"""


def get_timer_status() -> tuple[bool, str]:
    unit_path = get_systemd_user_dir() / TIMER_NAME
    if not unit_path.exists():
        return False, "Kurulu değil"
    if not shutil.which("systemctl"):
        return False, "Unit dosyaları mevcut (systemctl bulunamadı)"
    try:
        res = subprocess.run(
            ["systemctl", "--user", "is-active", TIMER_NAME],
            capture_output=True,
            text=True,
            timeout=5,
        )
        state = (res.stdout or res.stderr).strip()
        if res.returncode == 0 and state == "active":
            return True, "Aktif (arka planda çalışıyor)"
        return False, f"Kurulu ({state or 'pasif'})"
    except Exception as exc:
        return False, f"Durum okunamadı: {exc}"


def install_and_enable_timer(interval_minutes: int = 60) -> tuple[bool, str]:
    unit_dir = get_systemd_user_dir()
    unit_dir.mkdir(parents=True, exist_ok=True)
    (unit_dir / SERVICE_NAME).write_text(render_service_unit(), encoding="utf-8")
    (unit_dir / TIMER_NAME).write_text(render_timer_unit(interval_minutes), encoding="utf-8")

    if not shutil.which("systemctl"):
        return True, f"Unit dosyaları {unit_dir} içine yazıldı (systemctl bulunamadı)."

    try:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True, timeout=10)
        subprocess.run(
            ["systemctl", "--user", "enable", "--now", TIMER_NAME],
            check=True,
            timeout=10,
        )
        return True, f"Zamanlayıcı kuruldu ve etkinleştirildi (her {max(10, interval_minutes)} dk)."
    except Exception as exc:
        return False, f"Unit dosyaları yazıldı fakat systemctl hatası oluştu: {exc}"


def disable_and_remove_timer() -> tuple[bool, str]:
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "disable", "--now", TIMER_NAME],
            check=False,
            timeout=10,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    unit_dir = get_systemd_user_dir()
    for fname in (TIMER_NAME, SERVICE_NAME):
        p = unit_dir / fname
        if p.exists():
            p.unlink()
    if shutil.which("systemctl"):
        subprocess.run(
            ["systemctl", "--user", "daemon-reload"],
            check=False,
            timeout=10,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return True, "Arka plan systemd zamanlayıcısı kaldırıldı."
