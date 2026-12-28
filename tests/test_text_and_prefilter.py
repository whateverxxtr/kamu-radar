"""Tests for Turkish text normalization, classification, and strict binary pre-filter gates."""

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


def test_strict_prefilter_matching_and_hard_rejects() -> None:
    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 82.0},
        birth_year=1998,
        preferred_cities=["Ankara"],
        target_categories=["memur", "sozlesmeli", "isci", "akademik"],
        exclude_keywords=["gemi adamı", "temizlik"],
    )

    # 1. Truly matching posting passes all 7 gates
    good_job = JobPosting(
        source="kariyer_kapisi",
        external_id="1",
        title="Sözleşmeli Bilişim Personeli Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://example.com/1",
        category="sozlesmeli",
        city="Ankara",
        raw_text=(
            "Sağlık Bakanlığı Bilgi Sistemleri Genel Müdürlüğü emrinde istihdam edilmek üzere "
            "sözleşmeli bilişim personeli alınacaktır. Adayların fakültelerin dört yıllık "
            "Bilgisayar Mühendisliği lisans bölümünden mezun olması, 2024 KPSSP3 puan türünden "
            "en az 70 puan alması ve sınavın yapıldığı yılın Ocak ayı itibarıyla 35 yaşını "
            "doldurmamış olmak şartını taşıması gerekmektedir. Görev yeri Ankara Merkez teşkilatıdır."
        ),
    )
    res = run_prefilter(good_job, profile)
    assert res.passed is True
    assert res.hard_reject is False
    assert res.insufficient_text is False
    assert all(res.checks.values()) is True
    assert "Bilgisayar Mühendisliği" in res.matched_positions

    # 2. CRITICAL: Wrong department in same city/age/KPSS MUST hard-reject (no fake %70!)
    wrong_dept_job = JobPosting(
        source="kariyer_kapisi",
        external_id="wrong-dept",
        title="4/B Sözleşmeli Hemşire Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://example.com/wrong-dept",
        category="sozlesmeli",
        city="Ankara",
        raw_text=(
            "Bakanlığımız Ankara merkez ve taşra hastanelerinde görev yapmak üzere 4/B sözleşmeli "
            "Hemşire alımı yapılacaktır. Adayların Yükseköğretim kurumlarının Hemşirelik lisans "
            "programından mezun olmaları, 2024 KPSS (B) grubu KPSSP3 puan türünden en az 60 puan "
            "almış olmaları ve 35 yaşını doldurmamış olmak şartını sağlamaları gerekmektedir."
        ),
    )
    res_wrong = run_prefilter(wrong_dept_job, profile)
    assert res_wrong.passed is False
    assert res_wrong.hard_reject is True
    assert res_wrong.checks["department_ok"] is False
    assert any("Bilgisayar Mühendisliği" in r for r in res_wrong.blocking_reasons)

    # 3. Excluded keyword in title -> instant hard reject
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
    assert res_ex.checks["special_conditions_ok"] is False

    # 4. Faculty posting requires doctorate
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
    assert res_fac.checks["education_ok"] is False


def test_prefilter_quota_kpss_level_open_degree_and_short_text() -> None:
    profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 82.0},
        birth_year=1998,
        eligible_for_disabled_quota=False,
    )

    # 1. Engelli Kadrosu rejected by default, accepted when quota enabled
    disabled_job = JobPosting(
        source="iskur",
        external_id="iskur-eng-1",
        title="Büro İşçisi [Engelli Kadrosu]",
        institution="Devlet Su İşleri",
        url="https://esube.iskur.gov.tr/1",
        category="isci",
        city="Ankara",
        raw_text=(
            "Devlet Su İşleri Genel Müdürlüğü bünyesinde istihdam edilmek üzere geçerli "
            '"engelli" belgesi olanlar başvurabilir. Adayların herhangi bir lisans bölümünden '
            "mezun olmaları ve 2024 EKPSS/KPSS puanına sahip olmaları şartı aranmaktadır. "
            "Görev yeri Ankara olup başvurular İŞKUR üzerinden alınacaktır."
        ),
    )
    res_dis_off = run_prefilter(disabled_job, profile)
    assert res_dis_off.hard_reject is True
    assert res_dis_off.checks["special_conditions_ok"] is False

    profile_dis = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={"KPSSP3": 82.0},
        birth_year=1998,
        eligible_for_disabled_quota=True,
    )
    res_dis_on = run_prefilter(disabled_job, profile_dis)
    assert res_dis_on.hard_reject is False
    assert res_dis_on.passed is True

    # 2. KPSSP94 (Lise-only) and KPSSP93 (Önlisans-only) reject Lisans candidates
    lise_job = JobPosting(
        source="kariyer_kapisi",
        external_id="p94-1",
        title="Destek Personeli Alım İlanı",
        institution="Adalet Bakanlığı",
        url="https://example.com/p94",
        category="sozlesmeli",
        raw_text=(
            "Ortaöğretim kurumlarının herhangi bir alanından mezun olmak, 2024 yılı KPSSP94 "
            "puan türünden en az 70 puan almış olmak ve başvuru tarihi itibarıyla 35 yaşını "
            "doldurmamış olmak şartıyla sözleşmeli destek personeli alımı yapılacaktır."
        ),
    )
    res_p94 = run_prefilter(lise_job, profile)
    assert res_p94.hard_reject is True
    assert res_p94.checks["education_ok"] is False

    onlisans_job = JobPosting(
        source="kariyer_kapisi",
        external_id="p93-1",
        title="Büro Personeli Alım İlanı",
        institution="Tarım Bakanlığı",
        url="https://example.com/p93",
        category="sozlesmeli",
        raw_text=(
            "Yükseköğretim kurumlarının herhangi bir ön lisans programından mezun olmak ve "
            "2024 KPSSP93 puan türünden en az 65 puan almış olmak şartıyla sözleşmeli büro "
            "personeli istihdam edilecektir. Başvurular Kariyer Kapısı üzerinden yapılacaktır."
        ),
    )
    res_p93 = run_prefilter(onlisans_job, profile)
    assert res_p93.hard_reject is True
    assert res_p93.checks["education_ok"] is False

    # 3. 4001 / "herhangi bir lisans" passes department gate for Lisans candidate
    open_lisans_job = JobPosting(
        source="kariyer_kapisi",
        external_id="open-4001",
        title="Büro Personeli Alım İlanı",
        institution="İçişleri Bakanlığı",
        url="https://example.com/4001",
        category="sozlesmeli",
        city="Ankara",
        raw_text=(
            "Bakanlığımız merkez ve taşra teşkilatında görevlendirilmek üzere yükseköğretim "
            "kurumlarının herhangi bir lisans programından mezun (4001 nitelik kodu) ve 2024 "
            "KPSSP3 puan türünden en az 70 puan almış adaylar arasından sözleşmeli büro personeli "
            "alınacaktır. Başvurular e-Devlet Kariyer Kapısı üzerinden alınacaktır."
        ),
    )
    res_open = run_prefilter(open_lisans_job, profile)
    assert res_open.passed is True
    assert res_open.checks["department_ok"] is True

    # 4. Short RSS-only headline (<220 chars) -> insufficient_text=True, NEVER passed=True
    short_rss = JobPosting(
        source="kariyer_kapisi",
        external_id="rss-short",
        title="Sözleşmeli Personel Alım İlanı",
        institution="Ulaştırma Bakanlığı",
        url="https://example.com/short",
        category="sozlesmeli",
        raw_text="Sözleşmeli personel alınacaktır.",
    )
    res_short = run_prefilter(short_rss, profile)
    assert res_short.passed is False
    assert res_short.hard_reject is False
    assert res_short.insufficient_text is True


def test_prefilter_kpss_missing_vs_375_khk_waiver() -> None:
    no_kpss_profile = UserProfile(
        education_level="lisans",
        departments=["Bilgisayar Mühendisliği"],
        kpss_scores={},
        birth_year=1998,
    )

    # Mandatory KPSSP3 job rejects user without KPSS
    mandatory_kpss_job = JobPosting(
        source="kariyer_kapisi",
        external_id="kpss-req",
        title="Mühendis Alım İlanı",
        institution="DSİ",
        url="https://example.com/kpss-req",
        category="sozlesmeli",
        raw_text=(
            "Bilgisayar Mühendisliği lisans programından mezun olmak ve 2024 KPSSP3 puan "
            "türünden en az 70 puan almış olmak şartıyla sözleşmeli mühendis alımı yapılacaktır. "
            "Adayların 657 sayılı Devlet Memurları Kanununun 48 inci maddesindeki genel şartları "
            "taşıması zorunludur."
        ),
    )
    res_no = run_prefilter(mandatory_kpss_job, no_kpss_profile)
    assert res_no.hard_reject is True
    assert res_no.checks["kpss_ok"] is False

    # 375 KHK Sözleşmeli Bilişim Personeli with KPSS waiver (counts as 70) passes
    waived_job = JobPosting(
        source="kariyer_kapisi",
        external_id="bilisim-waiver",
        title="Sözleşmeli Bilişim Personeli Alım İlanı",
        institution="Sağlık Bakanlığı",
        url="https://example.com/waiver",
        category="sozlesmeli",
        raw_text=(
            "Bilgisayar Mühendisliği fakültesi lisans mezunu olmak şartıyla sözleşmeli bilişim "
            "personeli alınacaktır. Değerlendirmede KPSSP3 puanının %70'i esas alınır; "
            "KPSS puanı olmayan veya belge ibraz etmeyen adayın KPSS puanı 70 (yetmiş) olarak "
            "dikkate alınır. Başvurular Kariyer Kapısı üzerinden yapılacaktır."
        ),
    )
    res_waived = run_prefilter(waived_job, no_kpss_profile)
    assert res_waived.hard_reject is False
    assert res_waived.passed is True
    assert res_waived.checks["kpss_ok"] is True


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
