"""Tests for Ollama structured JSON parsing and hybrid EligibilityEngine."""

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.analyzer.ollama_client import parse_llm_json
from kamuradar.core.models import AppSettings, JobPosting, UserProfile


def test_parse_llm_json_handles_think_and_fences() -> None:
    raw = """<think>Aday bilgisayar mühendisi ve KPSSP3 84 puanı var.</think>
```json
{
  "verdict": "uygun",
  "score": 92,
  "matched_positions": ["Sözleşmeli Bilişim Personeli (Yazılım)"],
  "summary": "Adayın bölümü ve KPSS puanı ilandaki şartları karşılıyor.",
  "reasons_for": ["Bilgisayar Mühendisliği bölümü uygun", "KPSSP3 taban puanı (70) sağlanıyor"],
  "reasons_against": ["İngilizce YDS 60 belgesi kontrol edilmeli"],
  "extracted_deadline": "04.01.2027",
  "extracted_kpss": "KPSSP3 >= 70"
}
```"""
    parsed = parse_llm_json(raw)
    assert parsed["verdict"] == "uygun"
    assert parsed["score"] == 92
    assert parsed["matched_positions"] == ["Sözleşmeli Bilişim Personeli (Yazılım)"]
    assert parsed["extracted_deadline"] == "04.01.2027"


def test_engine_uses_ollama_when_available(monkeypatch) -> None:
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)

    monkeypatch.setattr(
        engine.ollama,
        "health_check",
        lambda: (True, "OK", ["qwen2.5:7b"]),
    )
    monkeypatch.setattr(
        engine.ollama,
        "analyze_eligibility",
        lambda model, job, profile, text: (
            {
                "verdict": "uygun",
                "score": 88,
                "matched_positions": ["Büro Personeli (BÜRO PRS-10)"],
                "summary": "Bilgisayar Programcılığı pozisyonuna uygunsunuz.",
                "reasons_for": ["Bölüm ve KPSS uygun"],
                "reasons_against": [],
                "extracted_deadline": "31.12.2026",
                "extracted_kpss": "KPSSP93 >= 60",
            },
            '{"verdict":"uygun"}',
        ),
    )

    profile = UserProfile(
        education_level="onlisans",
        departments=["Bilgisayar Programcılığı"],
        kpss_scores={"KPSSP93": 76.0},
    )
    job = JobPosting(
        id=1,
        source="kariyer_kapisi",
        external_id="kk-1",
        title="Sözleşmeli Personel Alım İlanı",
        institution="Kültür ve Turizm Bakanlığı",
        url="https://kariyerkapisi.gov.tr/IlanDetay?i=kk-1",
        category="sozlesmeli",
        raw_text="Bilgisayar Programcılığı ön lisans mezunu, KPSSP93 en az 60.",
    )

    res = engine.analyze(job, profile)
    assert res.verdict == "uygun"
    assert res.score == 88
    assert res.model_used == "ollama:qwen2.5:7b"
    assert res.matched_positions == ["Büro Personeli (BÜRO PRS-10)"]


def test_engine_falls_back_gracefully_when_ollama_offline(monkeypatch) -> None:
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)
    monkeypatch.setattr(
        engine.ollama,
        "health_check",
        lambda: (False, "Bağlantı reddedildi", []),
    )

    profile = UserProfile(departments=["İktisat"], kpss_scores={"KPSSP3": 81.0})
    job = JobPosting(
        id=2,
        source="resmi_gazete",
        external_id="rg-2",
        title="Uzman Yardımcısı Alım İlanı",
        institution="Hazine ve Maliye Bakanlığı",
        url="https://www.resmigazete.gov.tr/x.pdf",
        category="memur",
        raw_text="İktisat mezunu, KPSSP3 en az 75 puan.",
    )

    res = engine.analyze(job, profile)
    assert res.model_used == "prefilter-only"
    assert res.score >= 70
    assert any("Bağlantı reddedildi" in n for n in res.prefilter_notes)
