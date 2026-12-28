"""Tests for strict binary Ollama JSON parsing and Python-enforced EligibilityEngine."""

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.analyzer.ollama_client import parse_llm_json
from kamuradar.core.models import AppSettings, JobPosting, UserProfile


_ALL_TRUE_CHECKS = {
    "education_ok": True,
    "department_ok": True,
    "kpss_ok": True,
    "age_ok": True,
    "yds_ales_ok": True,
    "special_conditions_ok": True,
    "city_ok": True,
}


def test_parse_llm_json_handles_think_and_fences() -> None:
    raw = """<think>Aday bilgisayar mühendisi ve KPSSP3 84 puanı var, tüm şartlar tutuyor.</think>
```json
{
  "eligible": true,
  "matched_positions": ["Sözleşmeli Bilişim Personeli (Yazılım)"],
  "evidence_quote": "Bilgisayar Mühendisliği mezunu ve KPSSP3 >= 70",
  "checks": {
    "education_ok": true,
    "department_ok": true,
    "kpss_ok": true,
    "age_ok": true,
    "yds_ales_ok": true,
    "special_conditions_ok": true,
    "city_ok": true
  },
  "summary": "Adayın bölümü ve KPSS puanı ilandaki şartları birebir karşılıyor.",
  "reasons_for": ["Bilgisayar Mühendisliği bölümü uygun", "KPSSP3 taban puanı (70) sağlanıyor"],
  "blocking_reasons": [],
  "required_documents": ["Diploma", "KPSS Sonuç Belgesi"],
  "extracted_deadline": "04.01.2027",
  "extracted_kpss": "KPSSP3 >= 70"
}
```"""
    parsed = parse_llm_json(raw)
    assert parsed["eligible"] is True
    assert parsed["matched_positions"] == ["Sözleşmeli Bilişim Personeli (Yazılım)"]
    assert parsed["evidence_quote"] == "Bilgisayar Mühendisliği mezunu ve KPSSP3 >= 70"
    assert all(parsed["checks"].values()) is True
    assert parsed["blocking_reasons"] == []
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
                "eligible": True,
                "matched_positions": ["Büro Personeli (BÜRO PRS-10)"],
                "evidence_quote": "Bilgisayar Programcılığı ön lisans mezunu, KPSSP93 en az 60.",
                "checks": dict(_ALL_TRUE_CHECKS),
                "summary": "Bilgisayar Programcılığı pozisyonuna başvurabilirsiniz.",
                "reasons_for": ["Bölüm ve KPSS uygun"],
                "blocking_reasons": [],
                "required_documents": ["Diploma", "KPSS Sonuç Belgesi"],
                "extracted_deadline": "31.12.2026",
                "extracted_kpss": "KPSSP93 >= 60",
            },
            '{"eligible":true}',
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
        raw_text=(
            "Kültür ve Turizm Bakanlığı taşra teşkilatında istihdam edilmek üzere 4/B sözleşmeli "
            "Büro Personeli (BÜRO PRS-10) alınacaktır. Adayların yükseköğretim kurumlarının "
            "Bilgisayar Programcılığı ön lisans programından mezun olmaları ve 2024 KPSSP93 "
            "puan türünden en az 60 puan almış olmaları gerekmektedir."
        ),
    )

    res = engine.analyze(job, profile)
    assert res.verdict == "uygun"
    assert res.score == 100
    assert res.model_used == "ollama:qwen2.5:7b"
    assert res.matched_positions == ["Büro Personeli (BÜRO PRS-10)"]
    assert "Bilgisayar Programcılığı" in res.evidence_quote
    assert all(res.checks.values()) is True


def test_engine_python_hard_gate_overrides_hallucinated_ollama(monkeypatch) -> None:
    """Even if Ollama hallucinates eligible=True while a check fails, blocking_reasons exists, or matched_positions is empty, Python MUST force uygun_degil."""
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)
    monkeypatch.setattr(engine.ollama, "health_check", lambda: (True, "OK", ["qwen2.5:7b"]))

    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 85.0},
        birth_year=1998,
    )
    job = JobPosting(
        id=10,
        source="kariyer_kapisi",
        external_id="kk-override",
        title="Sözleşmeli Bilişim Personeli Alım İlanı",
        institution="Bakanlık",
        url="https://example.com/10",
        category="sozlesmeli",
        raw_text=(
            "Bakanlığımız bünyesinde istihdam edilmek üzere Bilgisayar Mühendisliği lisans "
            "programından mezun, 2024 KPSSP3 puan türünden en az 70 puan almış, İngilizce "
            "YDS'den en az 70 puan sahibi ve kamuda en az 3 yıl yazılım tecrübesi bulunan "
            "sözleşmeli bilişim personeli alınacaktır."
        ),
    )

    # Case A: eligible=True, but yds_ales_ok=False
    bad_checks = dict(_ALL_TRUE_CHECKS)
    bad_checks["yds_ales_ok"] = False
    monkeypatch.setattr(
        engine.ollama,
        "analyze_eligibility",
        lambda model, j, p, text: (
            {
                "eligible": True,
                "matched_positions": ["Yazılım Uzmanı"],
                "evidence_quote": "Bilgisayar Mühendisliği",
                "checks": bad_checks,
                "summary": "Çoğu şart tutuyor.",
                "reasons_for": ["Bölüm tutuyor"],
                "blocking_reasons": [],
                "required_documents": [],
                "extracted_deadline": "",
                "extracted_kpss": "KPSSP3 >= 70",
            },
            "{}",
        ),
    )
    res_a = engine.analyze(job, profile)
    assert res_a.verdict == "uygun_degil"
    assert res_a.matched_positions == []
    assert res_a.checks["yds_ales_ok"] is False
    assert len(res_a.reasons_against) >= 1

    # Case B: eligible=True and all checks True, but blocking_reasons non-empty
    monkeypatch.setattr(
        engine.ollama,
        "analyze_eligibility",
        lambda model, j, p, text: (
            {
                "eligible": True,
                "matched_positions": ["Yazılım Uzmanı"],
                "evidence_quote": "Bilgisayar Mühendisliği",
                "checks": dict(_ALL_TRUE_CHECKS),
                "summary": "Uygun gibi.",
                "reasons_for": ["Bölüm tutuyor"],
                "blocking_reasons": ["En az 3 yıl mesleki tecrübe şartı sağlanmıyor."],
                "required_documents": [],
                "extracted_deadline": "",
                "extracted_kpss": "KPSSP3 >= 70",
            },
            "{}",
        ),
    )
    res_b = engine.analyze(job, profile)
    assert res_b.verdict == "uygun_degil"
    assert res_b.matched_positions == []

    # Case C: eligible=True, but matched_positions=[]
    monkeypatch.setattr(
        engine.ollama,
        "analyze_eligibility",
        lambda model, j, p, text: (
            {
                "eligible": True,
                "matched_positions": [],
                "evidence_quote": "",
                "checks": dict(_ALL_TRUE_CHECKS),
                "summary": "Belki uyar.",
                "reasons_for": [],
                "blocking_reasons": [],
                "required_documents": [],
                "extracted_deadline": "",
                "extracted_kpss": "",
            },
            "{}",
        ),
    )
    res_c = engine.analyze(job, profile)
    assert res_c.verdict == "uygun_degil"
    assert res_c.matched_positions == []


def test_engine_marks_insufficient_text_as_kontrol_et_never_uygun(monkeypatch) -> None:
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)

    def _should_not_call(*_args, **_kwargs):
        raise AssertionError("Ollama must not be called when detail text is missing")

    monkeypatch.setattr(engine.ollama, "analyze_eligibility", _should_not_call)

    profile = UserProfile(departments=["Bilgisayar Mühendisliği"], kpss_scores={"KPSSP3": 80.0})
    short_job = JobPosting(
        id=99,
        source="kariyer_kapisi",
        external_id="short-99",
        title="Sözleşmeli Personel Alımı",
        institution="Tarım Bakanlığı",
        url="https://example.com/short",
        category="sozlesmeli",
        raw_text="Sözleşmeli personel alınacaktır.",
    )
    res = engine.analyze(short_job, profile)
    assert res.verdict == "kontrol_et"
    assert res.model_used == "missing-text"
    assert res.score == 0


def test_engine_falls_back_gracefully_when_ollama_offline(monkeypatch) -> None:
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)
    monkeypatch.setattr(
        engine.ollama,
        "health_check",
        lambda: (False, "Bağlantı reddedildi", []),
    )

    profile = UserProfile(
        education_level="lisans",
        departments=["İktisat"],
        kpss_scores={"KPSSP3": 81.0},
    )
    good_job = JobPosting(
        id=2,
        source="resmi_gazete",
        external_id="rg-2",
        title="Uzman Yardımcısı Alım İlanı",
        institution="Hazine ve Maliye Bakanlığı",
        url="https://www.resmigazete.gov.tr/x.pdf",
        category="memur",
        raw_text=(
            "Hazine ve Maliye Bakanlığı merkez teşkilatında görev yapmak üzere Uzman Yardımcısı "
            "alınacaktır. Adayların fakültelerin en az dört yıllık eğitim veren İktisat, Maliye "
            "veya İşletme lisans bölümlerinden mezun olmaları ve 2024 KPSSP3 puan türünden en az "
            "75 puan almış olmaları gerekmektedir."
        ),
    )

    res = engine.analyze(good_job, profile)
    assert res.model_used == "prefilter-only"
    assert res.verdict == "uygun"
    assert any("Bağlantı reddedildi" in n for n in res.prefilter_notes)

    bad_job = JobPosting(
        id=3,
        source="resmi_gazete",
        external_id="rg-3",
        title="Ebe Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://www.resmigazete.gov.tr/y.pdf",
        category="sozlesmeli",
        raw_text=(
            "Sağlık Bakanlığı taşra teşkilatında görevlendirilmek üzere yükseköğretim kurumlarının "
            "Ebelik lisans programından mezun ve 2024 KPSSP3 puan türünden en az 60 puan almış "
            "adaylar arasından sözleşmeli ebe alımı yapılacaktır."
        ),
    )
    res_bad = engine.analyze(bad_job, profile)
    assert res_bad.verdict == "uygun_degil"
    assert res_bad.model_used == "strict-prefilter"


def test_engine_auto_selects_installed_qwen35_when_default_missing(monkeypatch) -> None:
    """When DB default is qwen2.5:7b but user has qwen3.5:9b installed, engine MUST auto-use qwen3.5:9b."""
    settings = AppSettings(use_ollama=True, ollama_model="qwen2.5:7b")
    engine = EligibilityEngine(settings)

    monkeypatch.setattr(
        engine.ollama,
        "health_check",
        lambda: (True, "Ollama aktif (1 model yüklü: qwen3.5:9b).", ["qwen3.5:9b"]),
    )
    called_models: list[str] = []

    def fake_analyze(model, job, profile, text):
        called_models.append(model)
        return (
            {
                "eligible": True,
                "matched_positions": ["Bilişim Uzmanı"],
                "evidence_quote": "Bilgisayar Mühendisliği lisans mezunu ve KPSSP3 >= 70.",
                "checks": dict(_ALL_TRUE_CHECKS),
                "summary": "Şartlarınız uyuyor.",
                "reasons_for": ["Bölüm ve KPSS uygun"],
                "blocking_reasons": [],
                "required_documents": ["Diploma"],
                "extracted_deadline": "15.01.2027",
                "extracted_kpss": "KPSSP3 >= 70",
            },
            "{}",
        )

    monkeypatch.setattr(engine.ollama, "analyze_eligibility", fake_analyze)

    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 84.0},
    )
    job = JobPosting(
        id=42,
        source="sbb_kamuilan",
        external_id="sbb-42",
        title="Bilişim Personeli Alım İlanı",
        institution="Bakanlık",
        url="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=xyz",
        category="sozlesmeli",
        raw_text=(
            "Bakanlığımız bünyesinde istihdam edilmek üzere fakültelerin Bilgisayar Mühendisliği "
            "lisans programından mezun, 2024 KPSSP3 puan türünden en az 70 puan almış ve 35 yaşını "
            "doldurmamış adaylar arasından sözleşmeli bilişim personeli alınacaktır."
        ),
    )

    res = engine.analyze(job, profile)
    assert called_models == ["qwen3.5:9b"]
    assert res.model_used == "ollama:qwen3.5:9b"
    assert res.verdict == "uygun"


def test_ollama_client_sends_think_false_and_retries_400(monkeypatch) -> None:
    from kamuradar.analyzer.ollama_client import OllamaClient

    sent_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, status_code: int, body: dict | None = None) -> None:
            self.status_code = status_code
            self._body = body or {}

        def raise_for_status(self) -> None:
            if self.status_code >= 400:
                raise RuntimeError(f"HTTP {self.status_code}")

        def json(self) -> dict:
            return self._body

    class FakeHttpClient:
        def __init__(self, **_kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def post(self, _url: str, json: dict):
            sent_payloads.append(dict(json))
            # Simulate older Ollama rejecting `think: false` on first call
            if "think" in json:
                return FakeResp(400)
            return FakeResp(
                200,
                {
                    "message": {
                        "content": '{"eligible": false, "checks": {"education_ok": true, "department_ok": false, "kpss_ok": true, "age_ok": true, "yds_ales_ok": true, "special_conditions_ok": true, "city_ok": true}, "matched_positions": [], "evidence_quote": "", "summary": "Bölüm tutmuyor.", "reasons_for": [], "blocking_reasons": ["Bölüm tutmuyor."], "required_documents": [], "extracted_deadline": "", "extracted_kpss": ""}'
                    }
                },
            )

    monkeypatch.setattr("kamuradar.analyzer.ollama_client.httpx.Client", FakeHttpClient)
    client = OllamaClient()
    parsed, _raw = client.analyze_eligibility(
        "qwen3.5:9b",
        JobPosting(source="sbb_kamuilan", external_id="1", title="Test", institution="Kurum", url="https://x"),
        UserProfile(departments=["Bilgisayar Mühendisliği"]),
        "İlan metni",
    )
    assert sent_payloads[0].get("think") is False
    assert "think" not in sent_payloads[1]
    assert parsed["eligible"] is False
