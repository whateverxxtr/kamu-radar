"""Tests for SQLite persistence layer."""

from pathlib import Path

from kamuradar.core.database import Database
from kamuradar.core.models import AppSettings, EligibilityAnalysis, JobPosting, UserProfile


def test_profile_and_settings_roundtrip(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    profile = UserProfile(
        full_name="Test Aday",
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği", "Yazılım Mühendisliği"],
        kpss_scores={"KPSSP3": 84.5},
        yds_score=72.5,
        birth_year=1998,
        preferred_cities=["Ankara", "İzmir"],
        target_categories=["memur", "sozlesmeli", "isci", "akademik"],
        exclude_keywords=["şoför", "temizlik"],
        eligible_for_disabled_quota=True,
        eligible_for_exconvict_quota=False,
    )
    db.save_profile(profile)
    loaded = db.get_profile()
    assert loaded.full_name == "Test Aday"
    assert loaded.departments == ["Bilgisayar Mühendisliği", "Yazılım Mühendisliği"]
    assert loaded.kpss_scores["KPSSP3"] == 84.5
    assert loaded.yds_score == 72.5
    assert loaded.eligible_for_disabled_quota is True
    assert loaded.eligible_for_exconvict_quota is False
    assert loaded.is_configured() is True

    settings = AppSettings(ollama_model="qwen2.5:14b", scan_interval_minutes=30)
    db.save_settings(settings)
    loaded_s = db.get_settings()
    assert loaded_s.ollama_model == "qwen2.5:14b"
    assert loaded_s.scan_interval_minutes == 30
    assert loaded_s.notify_verdicts == ["uygun"]


def test_job_upsert_dedup_and_strict_notifications(tmp_path: Path) -> None:
    db = Database(tmp_path / "test.db")
    job = JobPosting(
        source="kariyer_kapisi",
        external_id="abc-123",
        title="Sözleşmeli Bilişim Personeli Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://kariyerkapisi.gov.tr/IlanDetay?i=abc-123",
        category="sozlesmeli",
        city="Ankara",
        raw_text="KPSSP3 en az 70 puan, Bilgisayar Mühendisliği mezunu.",
    )
    jid1, is_new1, _ = db.upsert_job(job)
    assert is_new1 is True

    # Re-upserting same source+external_id should not create duplicate
    jid2, is_new2, _ = db.upsert_job(job)
    assert jid1 == jid2
    assert is_new2 is False

    # Also insert a 'kontrol_et' job and verify it NEVER triggers notification
    jid_missing, _, _ = db.upsert_job(
        JobPosting(
            source="kariyer_kapisi",
            external_id="missing-1",
            title="Detaysız İlan",
            institution="Kurum X",
            url="https://kariyerkapisi.gov.tr/IlanDetay?i=missing-1",
            category="sozlesmeli",
            raw_text="Kısa özet",
        )
    )
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid_missing,
            verdict="kontrol_et",
            score=0,
            summary="Metin eksik.",
            model_used="missing-text",
        )
    )

    checks = {
        "education_ok": True,
        "department_ok": True,
        "kpss_ok": True,
        "age_ok": True,
        "yds_ales_ok": True,
        "special_conditions_ok": True,
        "city_ok": True,
    }
    db.save_analysis(
        EligibilityAnalysis(
            job_id=jid1,
            verdict="uygun",
            score=100,
            prefilter_score=100,
            matched_positions=["Kıdemli Yazılım Uzmanı"],
            evidence_quote="Bilgisayar Mühendisliği mezunu ve KPSSP3 >= 70",
            checks=checks,
            summary="Tüm başvuru şartlarınız uyuyor.",
            reasons_for=["Bilgisayar Mühendisliği uyuyor", "KPSSP3 >= 70"],
            extracted_deadline="15.01.2027",
            model_used="ollama:qwen2.5:7b",
        )
    )

    unnotified = db.get_unnotified_eligible_jobs()
    assert len(unnotified) == 1
    assert unnotified[0].job.id == jid1
    assert unnotified[0].job.deadline == "15.01.2027"
    assert unnotified[0].analysis is not None
    assert unnotified[0].analysis.checks == checks
    assert "Bilgisayar Mühendisliği" in unnotified[0].analysis.evidence_quote

    db.mark_notified([jid1])
    assert db.get_unnotified_eligible_jobs() == []

    db.set_job_status(jid1, "favori")
    stats = db.get_stats()
    assert stats["total"] == 2
    assert stats["uygun"] == 1
    assert stats["kontrol_et"] == 1
    assert stats["favori"] == 1
