"""Tests for Turkish text normalization, classification, and pre-filter logic."""

from kamuradar.analyzer.prefilter import build_focused_excerpt, run_prefilter
from kamuradar.core.models import JobPosting, UserProfile
from kamuradar.core.text_utils import (
    classify_job_category,
    extract_deadline_hint,
    extract_kpss_types,
    is_personnel_announcement,
    tr_fold,
    tr_lower,
)


def test_turkish_case_folding() -> None:
    assert tr_lower("İSTANBUL BİLİŞİM IĞDIR İŞÇİ") == "istanbul bilişim ığdır işçi"
    assert tr_fold("İSTANBUL BİLİŞİM IĞDIR") == "istanbul bilisim igdir"


def test_category_classification() -> None:
    assert classify_job_category("30 Çevre ve Şehircilik Uzman Yardımcısı Alacak") == "memur"
    assert classify_job_category("9 Sözleşmeli Bilişim Personeli Alım İlanı") == "sozlesmeli"
    assert classify_job_category("8.939 Sürekli İşçi Alım İlanı") == "isci"
    assert classify_job_category("23 Öğretim Üyesi Alım İlanı") == "akademik"


def test_resmi_gazete_personnel_filter() -> None:
    assert is_personnel_announcement(
        "Sanayi ve Teknoloji Bakanlığından:",
        "YATIRIM ALANI İLANI Çorum Yatırım Alanı olarak ilan edilmiştir.",
    ) is False
    assert is_personnel_announcement(
        "İçişleri Bakanlığından:",
        "4/B SÖZLEŞMELİ PERSONEL ALIMI İLANI. Adayların 2024 KPSS (B) grubu KPSSP3 puan türünden en az 60 puan almış olmaları gerekmektedir.",
    ) is True


def test_kpss_and_deadline_extraction() -> None:
    txt = "Başvurular 15.01.2027 tarihine kadar yapılacaktır. Adayların KPSSP3 ve P93 puan türünden en az 70 puan alması gerekir."
    assert extract_kpss_types(txt) == ["KPSSP3", "KPSSP93"]
    assert extract_deadline_hint(txt) == "15.01.2027"


def test_prefilter_matching_and_hard_rejects() -> None:
    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 82.0},
        birth_year=1998,
        preferred_cities=["Ankara"],
        target_categories=["memur", "sozlesmeli", "isci", "akademik"],
        exclude_keywords=["gemi adamı", "temizlik"],
    )

    good_job = JobPosting(
        source="kariyer_kapisi",
        external_id="1",
        title="Sözleşmeli Bilişim Personeli Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://example.com/1",
        category="sozlesmeli",
        city="Ankara",
        raw_text=(
            "Bilgisayar Mühendisliği lisans mezunu olmak, KPSSP3 puan türünden en az 70 puan almak, "
            "35 yaşını doldurmamış olmak. Görev yeri Ankara."
        ),
    )
    res = run_prefilter(good_job, profile)
    assert res.hard_reject is False
    assert res.score >= 80
    assert res.verdict_hint == "uygun"

    excluded_job = JobPosting(
        source="kariyer_kapisi",
        external_id="2",
        title="4/B Sözleşmeli Gemi Adamı Alım İlanı",
        institution="Tarım ve Orman Bakanlığı",
        url="https://example.com/2",
        category="sozlesmeli",
        raw_text="Gemi adamı alımı",
    )
    res_ex = run_prefilter(excluded_job, profile)
    assert res_ex.hard_reject is True
    assert res_ex.verdict_hint == "uygun_degil"

    faculty_job = JobPosting(
        source="resmi_gazete",
        external_id="3",
        title="39 Öğretim Üyesi Alım İlanı",
        institution="X Üniversitesi",
        url="https://example.com/3",
        category="akademik",
        raw_text="Profesör ve Doçent kadrolarına öğretim üyesi alınacaktır.",
    )
    res_fac = run_prefilter(faculty_job, profile)
    assert res_fac.hard_reject is True


def test_focused_excerpt_keeps_relevant_tail() -> None:
    profile = UserProfile(departments=["Bilgisayar Mühendisliği"], kpss_scores={"KPSSP3": 80.0})
    filler = "Genel başvuru kuralları metni. " * 400
    target_section = "\n\n[14] MÜHENDİS KADROSU: Bilgisayar Mühendisliği mezunu ve KPSSP3 en az 70 puan."
    job = JobPosting(
        source="resmi_gazete",
        external_id="huge",
        title="Çoklu Personel Alımı",
        institution="Bakanlık",
        url="https://example.com/huge",
        raw_text=filler + target_section,
    )
    excerpt = build_focused_excerpt(job, profile, max_chars=4000)
    assert len(excerpt) <= 4000
    assert "Bilgisayar Mühendisliği" in excerpt
