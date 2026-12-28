"""Tests for v0.2.0 features: active-only deadline filtering, reminders, ÖSYM codes, new scrapers, job chat, exporters, and REST API."""

from datetime import date, timedelta
import json
import sqlite3
import threading
from pathlib import Path

import httpx

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.analyzer.prefilter import run_prefilter
from kamuradar.core.database import Database
from kamuradar.core.models import AppSettings, EligibilityAnalysis, JobPosting, UserProfile
from kamuradar.core.nitelik_kodlari import extract_osym_codes, match_osym_codes
from kamuradar.core.text_utils import (
    days_until_deadline,
    is_deadline_active,
    normalize_deadline_iso,
    parse_turkish_date,
)
from kamuradar.scrapers.iskur import IskurScraper
from kamuradar.scrapers.osym import OsymScraper
from kamuradar.scrapers.yok_akademik import YokAkademikScraper
from kamuradar.services.api_server import build_api_server
from kamuradar.services.exporter import export_jobs_to_csv, export_jobs_to_ics


def test_turkish_date_parsing_and_active_checks() -> None:
    ref = date(2026, 12, 28)
    assert parse_turkish_date("31.12.2026", reference_date=ref) == date(2026, 12, 31)
    assert parse_turkish_date("7 Ocak", reference_date=ref) == date(2027, 1, 7)
    assert parse_turkish_date("24 Aralık - 7 Ocak", reference_date=ref) == date(2027, 1, 7)
    assert normalize_deadline_iso("15 Şubat 2027", reference_date=ref) == "2027-02-15"

    assert is_deadline_active("2026-12-28", today=ref) is True  # today => still active
    assert is_deadline_active("2027-01-10", today=ref) is True  # future / ongoing
    assert is_deadline_active("2026-12-27", today=ref) is False  # expired
    assert is_deadline_active("", today=ref) is True  # unknown deadline stays visible
    assert days_until_deadline("2026-12-31", today=ref) == 3


def test_active_only_filtering_and_deadline_reminders(tmp_path: Path) -> None:
    db = Database(tmp_path / "active.db")
    today = date(2026, 12, 28)

    expired_id, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="old-1",
            title="Süresi Geçmiş İlan",
            institution="Kurum A",
            url="https://example.com/old",
            deadline="20.12.2026",
        )
    )
    soon_id, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="soon-1",
            title="Devam Eden İlan (2 Gün Kaldı)",
            institution="Kurum B",
            url="https://example.com/soon",
            deadline="30.12.2026",
        )
    )
    future_id, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="future-1",
            title="Henüz Başlamamış İlan",
            institution="Kurum C",
            url="https://example.com/future",
            application_start="05.01.2027",
            deadline="20.01.2027",
        )
    )

    for jid in (expired_id, soon_id, future_id):
        db.save_analysis(
            EligibilityAnalysis(
                job_id=jid,
                verdict="uygun",
                score=88,
                required_documents=["Diploma", "KPSS Sonuç Belgesi"],
                model_used="ollama:qwen2.5:7b",
            )
        )

    # Active-only hides expired job, keeps ongoing and not-yet-started jobs
    active = db.list_jobs(active_only=True, today=today)
    ids = {it.job.id for it in active}
    assert expired_id not in ids
    assert soon_id in ids
    assert future_id in ids

    # Notifications also never include expired postings
    unnotified = db.get_unnotified_eligible_jobs(["uygun"], 60, today=today)
    assert expired_id not in {it.job.id for it in unnotified}

    # Auto-seeded checklist check
    soon_loaded = db.get_job(soon_id)
    assert soon_loaded is not None
    assert len(soon_loaded.job.checklist) == 2

    # 3-day reminder triggers for soon_id (2 days left), NOT for future_id (23 days) or expired_id
    rems = db.get_jobs_needing_deadline_reminder(thresholds=(3, 1), today=today)
    assert len(rems) == 1
    assert rems[0][0].job.id == soon_id
    assert rems[0][1] == 2
    assert rems[0][2] == 3

    # Marking threshold 3 prevents duplicate reminder until 1-day threshold
    db.mark_deadline_reminded(soon_id, 3)
    assert db.get_jobs_needing_deadline_reminder(thresholds=(3, 1), today=today) == []
    # Next day (1 day remaining) should trigger threshold 1
    rems_next = db.get_jobs_needing_deadline_reminder(thresholds=(3, 1), today=date(2026, 12, 29))
    assert len(rems_next) == 1
    assert rems_next[0][2] == 1


def test_v01_database_migration_preserves_data(tmp_path: Path) -> None:
    db_file = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(db_file))
    conn.executescript(
        """
        CREATE TABLE kv_store (key TEXT PRIMARY KEY, value_json TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE TABLE jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT NOT NULL, external_id TEXT NOT NULL, title TEXT NOT NULL,
            institution TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, category TEXT NOT NULL DEFAULT 'diger',
            city TEXT NOT NULL DEFAULT '', published_at TEXT NOT NULL DEFAULT '',
            deadline TEXT NOT NULL DEFAULT '', summary TEXT NOT NULL DEFAULT '',
            raw_text TEXT NOT NULL DEFAULT '', pdf_urls_json TEXT NOT NULL DEFAULT '[]',
            metadata_json TEXT NOT NULL DEFAULT '{}', content_hash TEXT NOT NULL DEFAULT '',
            first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
            user_status TEXT NOT NULL DEFAULT 'yeni', notified_at TEXT,
            UNIQUE(source, external_id)
        );
        CREATE TABLE analyses (
            job_id INTEGER PRIMARY KEY, verdict TEXT NOT NULL DEFAULT 'bekliyor',
            score INTEGER NOT NULL DEFAULT 0, prefilter_score INTEGER NOT NULL DEFAULT 0,
            prefilter_notes_json TEXT NOT NULL DEFAULT '[]', matched_positions_json TEXT NOT NULL DEFAULT '[]',
            summary TEXT NOT NULL DEFAULT '', reasons_for_json TEXT NOT NULL DEFAULT '[]',
            reasons_against_json TEXT NOT NULL DEFAULT '[]', extracted_deadline TEXT NOT NULL DEFAULT '',
            extracted_kpss TEXT NOT NULL DEFAULT '', model_used TEXT NOT NULL DEFAULT '',
            analyzed_at TEXT NOT NULL DEFAULT '', raw_response TEXT NOT NULL DEFAULT ''
        );
        INSERT INTO jobs(source, external_id, title, url, deadline, first_seen_at, last_seen_at)
        VALUES ('kariyer_kapisi', 'legacy-1', 'Eski Kayıt', 'https://example.com', '15.01.2027', '2026-12-20', '2026-12-20');
        INSERT INTO analyses(job_id, verdict, score, summary)
        VALUES (1, 'kismen_uygun', 70, 'Eski bulanık skor');
        """
    )
    conn.commit()
    conn.close()

    db = Database(db_file)
    item = db.get_job(1)
    assert item is not None
    assert item.job.deadline_iso == "2027-01-15"
    assert item.job.application_stage == "hazirlik"
    assert item.analysis is not None
    assert item.analysis.verdict == "bekliyor"


def test_osym_nitelik_kodlari_resolution_and_prefilter() -> None:
    text = (
        "2026 yılı KPSS-2026/2 Merkezi Yerleştirme Tercih Kılavuzu yayımlanmıştır. "
        "Kamu kurum ve kuruluşlarının Mühendis kadroları için 4531 ve 6551 ile 7304 nitelik "
        "kodları aranmaktadır. Ayrıca herhangi bir lisans programından mezun adayların "
        "başvurabileceği 4001 nitelik kodlu memur kadroları da kılavuzda yer almaktadır."
    )
    codes = extract_osym_codes(text)
    code_nums = [c.code for c in codes]
    assert "4531" in code_nums
    assert "6551" in code_nums
    assert "7304" in code_nums
    assert "4001" in code_nums
    assert "2026" not in code_nums  # calendar year must not false-trigger

    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        yds_score=75.0,
        certificates_and_licenses=["B sınıfı ehliyet"],
    )
    matched, conflicting = match_osym_codes(codes, profile)
    assert {c.code for c in matched} >= {"4531", "4001", "6551", "7304"}
    assert conflicting == []

    job = JobPosting(
        source="osym",
        external_id="kpss-2026-2",
        title="KPSS-2026/2 Tercih Kılavuzu",
        institution="ÖSYM",
        url="https://www.osym.gov.tr/x",
        category="memur",
        raw_text=text,
    )
    pre = run_prefilter(job, profile)
    assert any("4531" in c for c in pre.osym_codes)
    assert pre.passed is True
    assert pre.checks["department_ok"] is True
    assert any("4531" in p for p in pre.matched_positions)


def test_new_scrapers_html_parsers() -> None:
    iskur_html = """
    <table><tr>
      <td>
        <a id="ctl04_ctlGridAcikIslerListeDetail_ctl04_flag_00009941738"
           onclick="PopupJobDetails('/Istihdam/AcikIsIlanDetay.aspx?uiID=ABC','Kamu','0');return false;">Büro İşçisi</a>
        <span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_ctlIsverenDL">TÜRKİYE ŞEKER FABRİKALARI A.Ş.</span>
        <span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_ctlCalismaPeriyotDL">Daimi</span>
        <span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_ctlCalismaSekliDL">Tam Zamanlı</span>
        <span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_Label9">2</span>
      </td>
      <td><span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_ctlCalismaYeriDL">(Çalışma Yeri: ANKARA / MERKEZ)</span></td>
      <td><span id="ctl04_ctlGridAcikIslerListeDetail_ctl04_ctlSonBasvuruTarihi">04.01.2027</span></td>
    </tr></table>
    """
    iskur_rows = IskurScraper()._parse_result_rows(iskur_html)
    assert len(iskur_rows) == 1
    assert iskur_rows[0]["external_id"] == "00009941738"
    assert iskur_rows[0]["city"] == "Ankara"
    assert iskur_rows[0]["deadline_iso"] == "2027-01-04"

    osym_html = """
    <html><body>
      <a href="/kpss-2027-1-tercih">10 Ocak 2027 KPSS-2027/1: Bazı Kamu Kurum ve Kuruluşlarına Yerleştirme Yapmak İçin Tercih Kılavuzu</a>
      <a href="/kpss-2026-sonuc">28 Aralık 2026 KPSS-2026/2: Yerleştirme Sonuçları Açıklandı</a>
    </body></html>
    """
    osym_rows = OsymScraper()._parse_announcements(osym_html)
    assert len(osym_rows) == 1
    assert "Tercih Kılavuzu" in osym_rows[0]["title"]

    yok_html = """
    <html><body>
      <a href="/tr/announcements-detail/601">Yükseköğretim Kurulu Sözleşmeli Bilişim Personeli Alım İlanı 20.12.2026</a>
      <a href="/tr/announcements-detail/602">Ön Değerlendirme Sonuçları 15.12.2026</a>
    </body></html>
    """
    yok_rows = YokAkademikScraper()._parse_listing(yok_html)
    assert len(yok_rows) == 1
    assert "Bilişim Personeli" in yok_rows[0]["title"]


def test_exporters_and_local_rest_api(tmp_path: Path, monkeypatch) -> None:
    db = Database(tmp_path / "api.db")
    tomorrow = (date.today() + timedelta(days=5)).isoformat()
    jid, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="api-1",
            title="Sözleşmeli Bilişim Personeli",
            institution="Sağlık Bakanlığı",
            url="https://kariyerkapisi.gov.tr/IlanDetay?i=api-1",
            category="sozlesmeli",
            city="Ankara",
            deadline=tomorrow,
            deadline_iso=tomorrow,
            raw_text="Bilgisayar Mühendisliği, KPSSP3 >= 70, sözlü mülakat uygulanacaktır.",
        )
    )
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid,
            verdict="uygun",
            score=92,
            summary="Tam uyumlu.",
            required_documents=["Diploma", "SGK Hizmet Dökümü"],
            model_used="ollama:qwen2.5:7b",
        )
    )

    items = db.list_jobs(active_only=True)
    ics_path = tmp_path / "out.ics"
    csv_path = tmp_path / "out.csv"
    assert export_jobs_to_ics(items, ics_path) == 1
    assert export_jobs_to_csv(items, csv_path) == 1
    ics_txt = ics_path.read_text(encoding="utf-8")
    assert "BEGIN:VEVENT" in ics_txt
    assert "TRIGGER:-P3D" in ics_txt
    assert "TRIGGER:-P1D" in ics_txt
    assert "Sağlık Bakanlığı" in csv_path.read_text(encoding="utf-8-sig")

    # Mock Ollama chat for /api/jobs/<id>/ask
    monkeypatch.setattr(OllamaClient, "health_check", lambda self: (True, "OK", ["qwen2.5:7b"]))
    monkeypatch.setattr(
        OllamaClient,
        "ask_about_job",
        lambda self, model, job, profile, text, question, history=None: "Evet, sözlü mülakat uygulanmaktadır.",
    )

    server = build_api_server(db, host="127.0.0.1", port=0, token="secret123")
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        base = f"http://127.0.0.1:{port}"
        assert httpx.get(f"{base}/api/health").json()["status"] == "ok"
        # Auth enforcement
        assert httpx.get(f"{base}/api/jobs").status_code == 401
        hdrs = {"Authorization": "Bearer secret123"}
        r_jobs = httpx.get(f"{base}/api/jobs?active_only=true", headers=hdrs)
        assert r_jobs.status_code == 200
        assert r_jobs.json()["count"] == 1

        r_patch = httpx.patch(
            f"{base}/api/jobs/{jid}",
            headers=hdrs,
            json={
                "user_status": "favori",
                "application_stage": "evrak_teslim",
                "user_notes": "SGK dökümü hazır",
                "checklist": [{"text": "Diploma", "done": True}],
            },
        )
        assert r_patch.status_code == 200
        assert r_patch.json()["job"]["application_stage"] == "evrak_teslim"

        r_ask = httpx.post(
            f"{base}/api/jobs/{jid}/ask",
            headers=hdrs,
            json={"question": "Mülakat var mı?"},
        )
        assert r_ask.status_code == 200
        assert "mülakat" in r_ask.json()["answer"].lower()

        r_ics = httpx.get(f"{base}/api/export/calendar.ics", headers=hdrs)
        assert r_ics.status_code == 200
        assert "BEGIN:VCALENDAR" in r_ics.text
    finally:
        server.shutdown()
        server.server_close()
