"""Comprehensive test suite for all 7 KamuRadar v0.5.0 features."""

from __future__ import annotations

from datetime import date, timedelta
import json
from pathlib import Path

import httpx
from PySide6.QtWidgets import QApplication

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.core.database import Database
from kamuradar.core.models import (
    AppSettings,
    EligibilityAnalysis,
    FollowupAlert,
    JobPosting,
    UserProfile,
)
from kamuradar.core.text_utils import extract_job_badges_heuristic
from kamuradar.gui.main_window import MainWindow
from kamuradar.gui.theme import DARK_STYLESHEET
from kamuradar.scrapers.adalet_pgm import AdaletPgmScraper
from kamuradar.scrapers.registry import get_all_scrapers
from kamuradar.scrapers.yerel_yonetimler import YerelYonetimlerScraper
from kamuradar.services.api_server import EmbeddedApiServerManager
from kamuradar.services.followup_tracker import match_and_record_followups
from kamuradar.services.notifier import DesktopNotifier
from kamuradar.services.profile_pdf_parser import merge_into_profile, parse_profile_from_text


def test_summary_badges_heuristic_and_engine_persistence(tmp_path: Path):
    text_no_interview = (
        "T.C. Sağlık Bakanlığı 657 sayılı Kanunun 4/B maddesine göre toplam 52 adet sözleşmeli personel "
        "alınacaktır. Yazılı ve/veya sözlü sınav yapılmaksızın doğrudan KPSS (B) grubu puan sıralaması "
        "esas alınarak yerleştirme yapılacaktır. Başvurular Kariyer Kapısı (isealimkariyerkapisi.cbiko.gov.tr) "
        "üzerinden e-Devlet ile alınacaktır. Bilgisayar Mühendisliği lisans mezunu, KPSSP3 en az 70 puan."
    )
    badges = extract_job_badges_heuristic(
        "4/B Sözleşmeli Personel Alım İlanı",
        text_no_interview,
        source="kariyer_kapisi",
        category="sozlesmeli",
    )
    assert badges["interview_status"] == "yok"
    assert badges["quota_count"] == "52 kişi"
    assert badges["application_channel"] == "Kariyer Kapısı (e-Devlet)"
    assert badges["salary_or_contract"] == "4/B Sözleşmeli"

    text_with_interview = (
        "Bakanlığımız bünyesinde 375 sayılı KHK kapsamında 12 sözleşmeli bilişim personeli alınacaktır. "
        "Adaylar yazılı ve sözlü sınava (mülakat) tabi tutulacaktır. Başvurular kurum internet adresinden yapılacaktır."
    )
    b2 = extract_job_badges_heuristic("Sözleşmeli Bilişim Personeli Alımı", text_with_interview)
    assert b2["interview_status"] == "var"
    assert b2["quota_count"] == "12 kişi"
    assert b2["salary_or_contract"] == "375 KHK Sözleşmeli Bilişim"

    # Persistence roundtrip via EligibilityEngine + Database
    db = Database(tmp_path / "badges.db")
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="badge-1",
            title="4/B Sözleşmeli Personel Alım İlanı",
            institution="Sağlık Bakanlığı",
            url="https://kariyerkapisi.gov.tr/ilan/1",
            category="sozlesmeli",
            city="Ankara",
            deadline_iso=(date.today() + timedelta(days=10)).isoformat(),
            raw_text=text_no_interview,
        )
    )
    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 85.0},
    )
    settings = AppSettings(use_ollama=False)
    engine = EligibilityEngine(settings)
    ana = engine.analyze(db.get_job(jid).job, profile, allow_ollama=False)
    assert ana.interview_status == "yok"
    assert ana.quota_count == "52 kişi"
    assert ana.application_channel == "Kariyer Kapısı (e-Devlet)"
    assert ana.salary_or_contract == "4/B Sözleşmeli"

    db.save_analysis(ana)
    loaded = db.get_job(jid)
    assert loaded is not None and loaded.analysis is not None
    assert loaded.analysis.interview_status == "yok"
    assert loaded.analysis.quota_count == "52 kişi"
    assert loaded.analysis.application_channel == "Kariyer Kapısı (e-Devlet)"
    assert loaded.analysis.salary_or_contract == "4/B Sözleşmeli"


def test_new_portals_parsers_and_9_source_registry(tmp_path: Path):
    scrapers = get_all_scrapers()
    ids = {s.source_id for s in scrapers}
    assert len(scrapers) == 9
    assert {"yerel_yonetimler", "adalet_pgm", "yok_akademik", "sbb_kamuilan"}.issubset(ids)

    # Yerel Yönetimler HTML parser + follow-up notice capture
    yy = YerelYonetimlerScraper()
    yy_html = """
    <html><body>
      <a href="/ankara-buyuksehir-belediyesi-memur-alimi-ilani-duyuru-45210">
        ANKARA İLİ BÜYÜKŞEHİR BELEDİYE BAŞKANLIĞI İLK DEFA ATANMAK ÜZERE MEMUR ALIM İLANI
      </a>
      <a href="/ankara-buyuksehir-belediyesi-memur-alimi-sozlu-sinav-sonuclari-duyuru-45300">
        ANKARA İLİ BÜYÜKŞEHİR BELEDİYE BAŞKANLIĞI MEMUR ALIMI SÖZLÜ SINAV SONUÇLARI
      </a>
    </body></html>
    """
    yy_entries = yy._parse_listing(yy_html)
    assert len(yy_entries) == 1
    assert yy_entries[0]["external_id"] == "yy-45210"
    assert "Ankara" in yy_entries[0]["city"]
    assert len(yy.last_followup_notices) == 1
    assert "SONUÇLARI" in yy.last_followup_notices[0]["title"]

    # Adalet Bakanlığı PGM HTML parser + follow-up notice capture
    pgm = AdaletPgmScraper()
    pgm_html = """
    <html><body>
      <a href="/Home/SayfaDetay/2026-yili-sozlesmeli-muhendis-alimi-ilani">
        2026 Yılı Sözleşmeli Mühendis Alımı İlanı
      </a>
      <a href="/Home/SayfaDetay/2026-yili-sozlesmeli-muhendis-alimi-sozlu-sinav-sonuclari">
        2026 Yılı Sözleşmeli Mühendis Alımı Sözlü Sınav Sonuçları Duyurusu
      </a>
    </body></html>
    """
    pgm_entries = pgm._parse_listing(pgm_html)
    assert len(pgm_entries) == 1
    assert pgm_entries[0]["external_id"] == "pgm-2026-yili-sozlesmeli-muhendis-alimi-ilani"
    assert len(pgm.last_followup_notices) == 1
    assert "Sonuçları" in pgm.last_followup_notices[0]["title"]

    # Legacy DB migration enables yerel_yonetimler and adalet_pgm automatically
    db_path = tmp_path / "legacy_v043.db"
    db1 = Database(db_path)
    # Simulate an older DB that saved only 7 sources and hadn't run v0.5.0 migration
    with db1._connect() as conn:
        conn.execute("DELETE FROM kv_store WHERE key = 'migration_v050_new_sources'")
        conn.execute(
            "INSERT OR REPLACE INTO kv_store(key, value_json, updated_at) VALUES ('app_settings', ?, '2026-01-01')",
            (json.dumps({"enabled_sources": ["kariyer_kapisi", "resmi_gazete"]}),),
        )
    db2 = Database(db_path)
    migrated = db2.get_settings()
    assert "yerel_yonetimler" in migrated.enabled_sources
    assert "adalet_pgm" in migrated.enabled_sources


def test_followup_tracker_matching_and_dedup(tmp_path: Path):
    db = Database(tmp_path / "followup.db")
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="adalet_pgm",
            external_id="pgm-muh-1",
            title="2026 Yılı Sözleşmeli Mühendis Alımı İlanı",
            institution="Adalet Bakanlığı",
            url="https://pgm.adalet.gov.tr/Home/SayfaDetay/muhendis-alimi",
            category="sozlesmeli",
            deadline_iso=(date.today() + timedelta(days=5)).isoformat(),
        )
    )
    # Untracked job should NOT receive alerts
    notices = [
        {
            "source": "adalet_pgm",
            "title": "2026 Yılı Sözleşmeli Mühendis Alımı Başvuru Süresi Ek Süre Uzatımı",
            "url": "https://pgm.adalet.gov.tr/Home/SayfaDetay/muhendis-ek-sure",
            "institution": "Adalet Bakanlığı",
        },
        {
            "source": "adalet_pgm",
            "title": "2026 Yılı Sözleşmeli Mühendis Alımı Sözlü Sınav (Mülakat) Listesi",
            "url": "https://pgm.adalet.gov.tr/Home/SayfaDetay/muhendis-mulakat",
            "institution": "Adalet Bakanlığı",
        },
        {
            "source": "osym",
            "title": "KPSS Tercih Sonuçları Açıklandı",
            "url": "https://www.osym.gov.tr/sonuc",
            "institution": "ÖSYM",
        },
    ]
    assert match_and_record_followups(db, notices) == []

    # Mark job as favorite -> now matching notices are recorded!
    db.set_job_status(jid, "favori")
    alerts = match_and_record_followups(db, notices)
    assert len(alerts) == 2
    types = {a.alert_type for a in alerts}
    assert types == {"ek_sure", "mulakat"}

    # Re-running same notices deduplicates cleanly
    assert match_and_record_followups(db, notices) == []
    assert db.get_stats()["unseen_followups"] == 2

    db.mark_followup_alerts_seen()
    assert db.get_stats()["unseen_followups"] == 0


def test_telegram_and_discord_notifier(monkeypatch):
    posted: list[tuple[str, dict]] = []

    class DummyResp:
        status_code = 200

    def fake_post(self, url, **kwargs):
        posted.append((str(url), kwargs))
        return DummyResp()

    monkeypatch.setattr(httpx.Client, "post", fake_post)
    notifier = DesktopNotifier(
        telegram_bot_token="123456:FAKE_TOKEN",
        telegram_chat_id="987654321",
        discord_webhook_url="https://discord.com/api/webhooks/111/abc",
    )
    notifier._notify_send = None  # isolate remote channels

    report = notifier.send_with_report(
        "KamuRadar • BAŞVURABİLİRSİN",
        "Adalet Bakanlığı\nSözleşmeli Mühendis Alımı",
        click_url="https://pgm.adalet.gov.tr/ilan",
    )
    assert report["Telegram"] is True
    assert report["Discord"] is True
    assert len(posted) == 2

    tg_url, tg_kwargs = posted[0]
    assert "api.telegram.org/bot123456:FAKE_TOKEN/sendMessage" in tg_url
    assert tg_kwargs["json"]["chat_id"] == "987654321"
    assert "Resmi İlanı Aç" in tg_kwargs["json"]["text"]

    dc_url, dc_kwargs = posted[1]
    assert "discord.com/api/webhooks/111/abc" in dc_url
    assert dc_kwargs["json"]["embeds"][0]["title"] == "KamuRadar • BAŞVURABİLİRSİN"

    # Follow-up notification test
    alert = FollowupAlert(
        id=7,
        job_id=1,
        alert_type="mulakat",
        title="Sözlü Sınav Takvimi Açıklandı",
        url="https://pgm.adalet.gov.tr/mulakat",
        source="adalet_pgm",
        job_title="Mühendis Alımı",
        job_institution="Adalet Bakanlığı",
    )
    sent_ids = notifier.notify_followup_alerts([alert])
    assert sent_ids == [7]


def test_pdf_profile_parser_and_multi_profile_db(tmp_path: Path):
    kpss_text = """
    T.C. ÖLÇME, SEÇME VE YERLEŞTİRME MERKEZİ (ÖSYM)
    2024-KPSS LİSANS SONUÇ BELGESİ
    T.C. Kimlik No: 12345678901
    Adı Soyadı: ALİ VELİ YILMAZ
    Doğum Tarihi: 14.03.1997
    PUAN TÜRÜ     PUANI      BAŞARI SIRASI
    KPSSP1        82,45120   12.400
    KPSSP3        87,64890   4.120
    KPSSP48       79,25000   18.300
    """
    parsed_kpss = parse_profile_from_text(kpss_text)
    assert parsed_kpss.full_name == "Ali Veli Yılmaz"
    assert parsed_kpss.birth_year == 1997
    assert parsed_kpss.education_level == "lisans"
    assert parsed_kpss.kpss_scores["KPSSP3"] == 87.65
    assert parsed_kpss.kpss_scores["KPSSP1"] == 82.45
    assert parsed_kpss.kpss_scores["KPSSP48"] == 79.25

    grad_text = """
    YÜKSEKÖĞRETİM MEZUN BELGESİ (e-Devlet Barkodlu)
    Öğrenim Düzeyi: LİSANS
    Program / Bölüm: BİLGİSAYAR MÜHENDİSLİĞİ (İNGİLİZCE)
    ALES Puanı: 81,50
    YDS Puanı: 77,50
    """
    parsed_grad = parse_profile_from_text(grad_text)
    assert parsed_grad.education_level == "lisans"
    assert "Bilgisayar Mühendisliği" in parsed_grad.departments
    assert parsed_grad.ales_score == 81.5
    assert parsed_grad.yds_score == 77.5

    existing = UserProfile(preferred_cities=["Ankara", "İzmir"], extra_notes="Özel notum")
    merged, changes1 = merge_into_profile(existing, parsed_kpss)
    merged, changes2 = merge_into_profile(merged, parsed_grad)
    assert merged.preferred_cities == ["Ankara", "İzmir"]  # preserved!
    assert merged.extra_notes == "Özel notum"  # preserved!
    assert merged.kpss_scores["KPSSP3"] == 87.65
    assert "Bilgisayar Mühendisliği" in merged.departments
    assert changes1 and changes2

    # Multi-profile DB operations
    db = Database(tmp_path / "profiles.db")
    db.save_profile(merged)
    assert len(db.list_profiles()) == 1

    pid2, _ = db.create_profile(
        "Ön Lisans Adayı",
        UserProfile(
            full_name="Ayşe",
            education_level="onlisans",
            departments=["Bilgisayar Programcılığı"],
            kpss_scores={"KPSSP93": 90.0},
        ),
        activate=True,
    )
    assert len(db.list_profiles()) == 2
    assert db.get_active_profile_id() == pid2
    assert db.get_profile().education_level == "onlisans"

    # Switch back to default
    prof_back = db.switch_profile("default")
    assert prof_back.education_level == "lisans"
    assert prof_back.kpss_scores["KPSSP3"] == 87.65

    # Delete second profile succeeds, cannot delete last profile
    assert db.delete_profile(pid2) is True
    assert len(db.list_profiles()) == 1
    assert db.delete_profile("default") is False


def test_mobile_pwa_and_embedded_server_lifecycle(tmp_path: Path):
    db = Database(tmp_path / "pwa.db")
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="pwa-1",
            title="Sözleşmeli Mühendis",
            institution="TÜBİTAK",
            url="https://kariyerkapisi.gov.tr/pwa-1",
            category="sozlesmeli",
            deadline_iso=(date.today() + timedelta(days=7)).isoformat(),
        )
    )
    db.add_followup_alert(
        job_id=jid,
        alert_type="ek_sure",
        title="Başvuru Süresi Uzatıldı",
        url="https://kariyerkapisi.gov.tr/ek-sure",
        source="kariyer_kapisi",
    )

    mgr = EmbeddedApiServerManager()
    url = mgr.start(db, host="127.0.0.1", port=0, token="secret123")
    assert mgr.is_running
    try:
        with httpx.Client(timeout=5.0) as client:
            # Static PWA shell loads without Bearer token so login modal renders cleanly
            r_home = client.get(f"{url}/")
            assert r_home.status_code == 200
            assert "KamuRadar Mobil" in r_home.text
            assert "/manifest.json" in r_home.text

            r_man = client.get(f"{url}/manifest.json")
            assert r_man.status_code == 200
            assert r_man.json()["short_name"] == "KamuRadar"

            r_sw = client.get(f"{url}/sw.js")
            assert r_sw.status_code == 200
            assert "serviceWorker" in r_home.text and "CACHE_NAME" in r_sw.text

            r_ico = client.get(f"{url}/icon.svg")
            assert r_ico.status_code == 200 and "<svg" in r_ico.text

            # API routes remain Bearer-protected
            assert client.get(f"{url}/api/followups").status_code == 401
            hdrs = {"Authorization": "Bearer secret123"}
            r_fu = client.get(f"{url}/api/followups?unseen_only=true", headers=hdrs)
            assert r_fu.status_code == 200
            assert r_fu.json()["count"] == 1
            assert r_fu.json()["items"][0]["alert_type"] == "ek_sure"

            r_seen = client.post(f"{url}/api/followups/seen", json={}, headers=hdrs)
            assert r_seen.status_code == 200
            assert db.get_stats()["unseen_followups"] == 0
    finally:
        mgr.stop()
    assert not mgr.is_running


def test_gui_v050_badges_compare_calendar_followups_and_profiles(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(DARK_STYLESHEET)

    db = Database(tmp_path / "gui_v050.db")
    db.save_settings(AppSettings(use_ollama=False, auto_check_updates=False))
    db.save_profile(
        UserProfile(
            full_name="Ahmet",
            education_level="lisans",
            departments=["Bilgisayar Mühendisliği"],
            kpss_scores={"KPSSP3": 86.0},
        )
    )
    d_soon = (date.today() + timedelta(days=2)).isoformat()
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="gui-v050-1",
            title="4/B Sözleşmeli Bilgisayar Mühendisi Alımı",
            institution="T.C. Ulaştırma Bakanlığı",
            url="https://kariyerkapisi.gov.tr/gui-1",
            category="sozlesmeli",
            city="Ankara",
            deadline=d_soon,
            deadline_iso=d_soon,
            raw_text="Bilgisayar Mühendisliği mezunu KPSSP3 70 puan, mülakatsız alım.",
        )
    )
    db.set_job_status(jid, "favori")
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid,
            verdict="uygun",
            score=100,
            matched_positions=["Bilgisayar Mühendisi (4/B)"],
            evidence_quote="Bilgisayar Mühendisliği lisans mezunu ve KPSSP3 en az 70 puan.",
            checks={
                "education_ok": True,
                "department_ok": True,
                "kpss_ok": True,
                "age_ok": True,
                "yds_ales_ok": True,
                "special_conditions_ok": True,
                "city_ok": True,
            },
            summary="Tüm şartlarınız eksiksiz tutuyor.",
            required_documents=["KPSS Sonuç Belgesi", "e-Devlet Mezuniyet Belgesi"],
            interview_status="yok",
            quota_count="52 kişi",
            application_channel="Kariyer Kapısı (e-Devlet)",
            salary_or_contract="4/B Sözleşmeli",
            model_used="ollama:qwen3.5:9b",
        )
    )
    db.add_followup_alert(
        job_id=jid,
        alert_type="ek_sure",
        title="Ulaştırma Bakanlığı Mühendis Alımı Başvuru Süresi Uzatıldı",
        url="https://kariyerkapisi.gov.tr/ek-sure",
        source="kariyer_kapisi",
    )

    win = MainWindow(db)
    app.processEvents()
    try:
        # 4 main tabs exist
        assert win.tabs.count() == 4
        assert "Karşılaştırma" in win.tabs.tabText(1)

        # Follow-up banner visible and per-job follow-up rendered
        assert not win.followup_bar.isHidden()
        assert "Ek Süre" in win.followup_bar_lbl.text()
        assert not win.job_followups_browser.isHidden()

        # 4 summary badges appear in AI Karar Raporu HTML
        report_html = win.report_browser.toHtml()
        assert "Mülakat: Yok" in report_html
        assert "52 kişi" in report_html
        assert "4/B Sözleşmeli" in report_html
        assert "Kariyer Kapısı" in report_html

        # Compare & Calendar tab populated
        assert win.compare_calendar_widget.compare_table.rowCount() == 1
        assert len(win.compare_calendar_widget._jobs_by_date) == 1

        # Marking followups seen hides banner
        win._mark_all_followups_seen()
        assert win.followup_bar.isHidden()

        # Multi-profile creation via MainWindow callback works cleanly
        win._on_profile_created("İkinci Profil")
        assert win.profile_widget.profile_combo.count() == 2
    finally:
        win._stop_workers()
        win.close()
