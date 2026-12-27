"""Headless PySide6 GUI smoke tests (run with QT_QPA_PLATFORM=offscreen or xvfb-run)."""

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from kamuradar.core.database import Database
from kamuradar.core.models import EligibilityAnalysis, JobPosting, UserProfile
from kamuradar.gui.main_window import MainWindow


def _get_app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_main_window_renders_jobs_and_profile(tmp_path: Path) -> None:
    _get_app()
    db = Database(tmp_path / "gui.db")
    db.save_profile(
        UserProfile(
            full_name="Cachy User",
            education_level="lisans",
            departments=["Bilgisayar Mühendisliği"],
            kpss_scores={"KPSSP3": 85.0},
            birth_year=1997,
        )
    )
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="ui-1",
            title="Sözleşmeli Bilişim Personeli Alımı",
            institution="Tarım ve Orman Bakanlığı",
            url="https://kariyerkapisi.gov.tr/IlanDetay?i=ui-1",
            category="sozlesmeli",
            city="Ankara",
            raw_text="Bilgisayar Mühendisliği, KPSSP3 >= 70",
        )
    )
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid,
            verdict="uygun",
            score=94,
            matched_positions=["Yazılım Uzmanı"],
            summary="Şartlarınız tam uyumlu.",
            reasons_for=["Bölüm uyumlu", "KPSS yeterli"],
            model_used="ollama:qwen2.5:7b",
        )
    )

    win = MainWindow(db)
    assert win.table.rowCount() == 1
    assert win.stat_uygun.val_label.text() == "1"
    assert "Şartlarınız tam uyumlu" in win.report_browser.toHtml()
    assert win.profile_widget.dept_edit.text() == "Bilgisayar Mühendisliği"

    # Modify profile via widget and verify roundtrip
    win.profile_widget.cities_edit.setText("Ankara, Eskişehir")
    built = win.profile_widget.build_profile()
    assert built.preferred_cities == ["Ankara", "Eskişehir"]
    assert built.kpss_scores["KPSSP3"] == 85.0

    win.quit_app()


def test_wayland_env_and_cosmic_notification_hint(monkeypatch) -> None:
    from kamuradar.gui.main_window import _configure_wayland_env
    from kamuradar.services.notifier import DesktopNotifier

    monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-1")
    _configure_wayland_env()
    assert os.environ["QT_QPA_PLATFORM"] == "wayland;xcb"

    captured_cmd: list[str] = []

    def fake_run(cmd, **_kwargs):
        captured_cmd.extend(cmd)

    monkeypatch.setattr("kamuradar.services.notifier.shutil.which", lambda _: "/usr/bin/notify-send")
    monkeypatch.setattr("kamuradar.services.notifier.subprocess.run", fake_run)

    notifier = DesktopNotifier()
    assert notifier.send("Başlık", "İçerik") is True
    assert "--hint=string:desktop-entry:kamuradar" in captured_cmd
    assert "--app-name=KamuRadar" in captured_cmd
