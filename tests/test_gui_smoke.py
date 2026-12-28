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


def test_main_window_renders_binary_table_checklist_and_profile(tmp_path: Path) -> None:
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
    jid_ok, _, _ = db.upsert_job(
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
            job_id=jid_ok,
            verdict="uygun",
            score=100,
            matched_positions=["Yazılım Uzmanı"],
            evidence_quote="Bilgisayar Mühendisliği mezunu ve KPSSP3 >= 70",
            checks={
                "education_ok": True,
                "department_ok": True,
                "kpss_ok": True,
                "age_ok": True,
                "yds_ales_ok": True,
                "special_conditions_ok": True,
                "city_ok": True,
            },
            summary="Tüm başvuru şartlarını sağlıyorsunuz.",
            reasons_for=["Bölüm uyumlu", "KPSS yeterli"],
            model_used="ollama:qwen2.5:7b",
        )
    )

    jid_no, _, _ = db.upsert_job(
        JobPosting(
            source="iskur",
            external_id="ui-2",
            title="Marangoz [Engelli Kadrosu]",
            institution="Orman Genel Müdürlüğü",
            url="https://esube.iskur.gov.tr/2",
            category="isci",
            city="Ankara",
            raw_text="Marangoz alımı engelli kadrosu",
        )
    )
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid_no,
            verdict="uygun_degil",
            score=0,
            checks={"special_conditions_ok": False},
            summary="Yalnızca engelli adaylara yönelik kadro.",
            reasons_against=["Yalnızca engelli adaylara yönelik kadro."],
            model_used="strict-prefilter",
        )
    )

    win = MainWindow(db)
    # 5 columns (no % score column!)
    assert win.table.columnCount() == 5
    assert win.table.rowCount() == 2
    assert win.stat_total.val_label.text() == "2"
    assert win.stat_uygun.val_label.text() == "1"
    assert win.stat_kontrol.val_label.text() == "0"

    first_badge = win.table.item(0, 0).text()
    assert "Başvurabilirsin" in first_badge
    assert "%" not in first_badge

    html = win.report_browser.toHtml()
    assert "Şart Kontrol Tablosu" in html
    assert "İlandan Kanıt" in html
    assert "Tüm başvuru şartlarını sağlıyorsunuz" in html

    # Toggle quick "Sadece Başvurabileceklerimi Göster" filter
    win.only_eligible_cb.setChecked(True)
    assert win.table.rowCount() == 1
    win.only_eligible_cb.setChecked(False)
    assert win.table.rowCount() == 2

    # Modify profile via widget and verify quota checkboxes roundtrip
    assert win.profile_widget.dept_edit.text() == "Bilgisayar Mühendisliği"
    win.profile_widget.cities_edit.setText("Ankara, Eskişehir")
    win.profile_widget.disabled_quota_cb.setChecked(True)
    built = win.profile_widget.build_profile()
    assert built.preferred_cities == ["Ankara", "Eskişehir"]
    assert built.kpss_scores["KPSSP3"] == 85.0
    assert built.eligible_for_disabled_quota is True

    # Verify header update button & banner show when update is available and auto-restart schedules cleanly
    from kamuradar.services.updater import UpdateApplyResult, UpdateCheckResult

    assert win.update_bar.isHidden() is True
    assert win.header_update_btn.isHidden() is True
    win._on_update_checked(
        UpdateCheckResult(
            current_version="0.4.1",
            remote_version="0.5.0",
            remote_commit="abcdef123456",
            commit_message="v0.5.0: Yeni özellik",
            update_available=True,
        )
    )
    assert win.update_bar.isHidden() is False
    assert win.header_update_btn.isHidden() is False
    assert "Güncelleme Var" in win.header_update_btn.text()
    assert "v0.5.0" in win.update_bar_lbl.text()

    win._on_update_applied(
        UpdateApplyResult(
            ok=True,
            old_version="0.4.1",
            new_version="0.5.0",
            new_commit="abcdef123456",
            message="KamuRadar v0.5.0 kuruldu!",
            restart_required=True,
        )
    )
    assert win._restart_timer.isActive() is True
    assert "Yeniden başlatılıyor" in win.header_update_btn.text()

    # Verify auto-persisting detected Ollama model (e.g. qwen3.5:9b) into DB + header pill
    win._on_ollama_status_changed(True, "Ollama aktif (1 model yüklü: qwen3.5:9b).", "qwen3.5:9b")
    assert db.get_settings().ollama_model == "qwen3.5:9b"
    assert "qwen3.5:9b" in win.ollama_pill.text()

    assert win.settings_widget.auto_update_cb.isChecked() is True
    win.settings_widget.auto_update_cb.setChecked(False)
    assert win.settings_widget.build_settings().auto_check_updates is False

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
