"""Strict conjunctive Turkish pre-filter (no fuzzy % scoring) and focused excerpt builder."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from kamuradar.core.models import JOB_CATEGORIES, JobPosting, UserProfile
from kamuradar.core.nitelik_kodlari import extract_osym_codes, match_osym_codes
from kamuradar.core.text_utils import (
    extract_deadline_hint,
    extract_kpss_types,
    extract_required_documents_heuristic,
    tr_fold,
    tr_lower,
)


CATEGORY_NAME_MAP = dict(JOB_CATEGORIES)
MIN_DETAIL_TEXT_CHARS = 220


@dataclass
class PrefilterResult:
    passed: bool  # True only if all deterministic hard gates passed and enough text exists
    hard_reject: bool = False
    insufficient_text: bool = False
    checks: dict[str, bool] = field(default_factory=dict)
    matched_positions: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    reasons_for: list[str] = field(default_factory=list)
    blocking_reasons: list[str] = field(default_factory=list)
    required_documents: list[str] = field(default_factory=list)
    osym_codes: list[str] = field(default_factory=list)
    extracted_kpss: str = ""
    extracted_deadline: str = ""


_AGE_LIMIT_RE = re.compile(
    r"(\d{2})\s*(?:\([^)]+\))?\s*yaşını\s+doldurmamış\s+olmak",
    re.IGNORECASE,
)

_KPSS_MIN_RE = re.compile(
    r"(?:KPSS\s*-?\s*)?(P\s*\d{1,3})[^\n.]{0,60}?(?:en\s+az|asgari|taban)\s*(\d{2}(?:[.,]\d+)?)",
    re.IGNORECASE,
)

_YDS_MIN_RE = re.compile(
    r"(?:YDS|YÖKDİL|yabancı\s+dil)[^\n.]{0,55}?(?:en\s+az|asgari)\s*(\d{2,3})\s*(?:puan|ve\s+üzeri)?",
    re.IGNORECASE,
)

_EDUCATION_RANK = {
    "lise": 1,
    "onlisans": 2,
    "lisans": 3,
    "yuksek_lisans": 4,
    "doktora": 5,
}

_OPEN_DEGREE_PHRASES = {
    "lise": (
        "herhangi bir ortaogretim",
        "ortaogretim kurumlarinin herhangi",
        "lise ve dengi okul",
        "herhangi bir lise",
    ),
    "onlisans": (
        "herhangi bir on lisans",
        "herhangi bir onlisans",
        "on lisans programlarinin herhangi",
        "onlisans programlarinin herhangi",
    ),
    "lisans": (
        "herhangi bir lisans",
        "lisans programlarinin herhangi",
        "dort yillik herhangi bir",
        "4 yillik herhangi bir",
    ),
}

_OPEN_DEGREE_CODE = {
    "lise": "2001",
    "onlisans": "3001",
    "lisans": "4001",
    "yuksek_lisans": "4001",
    "doktora": "4001",
}


def _department_stems(dept: str) -> list[str]:
    """Generate strict folded phrases for a department (e.g. 'Bilgisayar Mühendisliği' -> 'bilgisayar muhendis')."""
    folded = tr_fold(dept).strip()
    if not folded:
        return []
    stems = [folded]
    # Trim common Turkish inflectional suffixes on the final word (e.g. mühendisliği -> mühendis)
    words = folded.split()
    if words:
        last = words[-1]
        for suf in ("ligi", "ligi", "ciligi", "bolumu", "programi", "ogretmenligi", "bilimleri"):
            if last.endswith(suf) and len(last) > len(suf) + 3:
                trimmed = " ".join([*words[:-1], last[: -len(suf)]])
                if len(trimmed) >= 5:
                    stems.append(trimmed)
                break
        if last.startswith("muhendis"):
            stems.append(" ".join([*words[:-1], "muhendis"]))
    return list(dict.fromkeys(stems))


def run_prefilter(job: JobPosting, profile: UserProfile) -> PrefilterResult:
    """Strict conjunctive eligibility gate. Any single violated hard rule => hard_reject=True."""
    title_l = tr_lower(job.title)
    title_f = tr_fold(job.title)
    raw_body = (job.raw_text or "").strip()
    full_text = f"{job.institution}\n{job.title}\n{job.city}\n{raw_body}"
    full_l = tr_lower(full_text)
    full_f = tr_fold(full_text)

    checks: dict[str, bool] = {
        "education_ok": True,
        "department_ok": True,
        "kpss_ok": True,
        "age_ok": True,
        "yds_ales_ok": True,
        "special_conditions_ok": True,
        "city_ok": True,
    }
    notes: list[str] = []
    reasons_for: list[str] = []
    blocking_reasons: list[str] = []

    kpss_types = extract_kpss_types(full_text)
    extracted_kpss = ", ".join(kpss_types[:6])
    extracted_deadline = job.deadline or extract_deadline_hint(full_text)
    required_docs = extract_required_documents_heuristic(full_text)

    detected_codes = extract_osym_codes(full_text)
    osym_code_labels = [f"{c.code} — {c.title}" for c in detected_codes]

    def _reject(reason: str) -> PrefilterResult:
        if reason not in blocking_reasons:
            blocking_reasons.append(reason)
        return PrefilterResult(
            passed=False,
            hard_reject=True,
            checks=checks,
            notes=notes,
            reasons_for=reasons_for,
            blocking_reasons=blocking_reasons,
            required_documents=required_docs,
            osym_codes=osym_code_labels,
            extracted_kpss=extracted_kpss,
            extracted_deadline=extracted_deadline,
        )

    # 1. Category preference check
    if profile.target_categories and job.category not in profile.target_categories:
        cat_label = CATEGORY_NAME_MAP.get(job.category, job.category)
        checks["special_conditions_ok"] = False
        return _reject(f"Kadro türü ({cat_label}) takip tercihlerinizde kapalı.")

    # 2. Exclude keywords check (title match)
    for kw in profile.exclude_keywords:
        kw_f = tr_fold(kw)
        if kw_f and kw_f in title_f:
            checks["special_conditions_ok"] = False
            return _reject(f"Hariç tutulan kelime eşleşti: '{kw}'.")

    # 3. Special quota check: Engelli / Eski Hükümlü / TMY only postings
    is_disabled_only = (
        "engelli kadrosu" in title_l
        or "engelli işçi" in title_l
        or "engelli personel" in title_l
        or "ekpss" in title_l
        or 'geçerli "engelli" belgesi olanlar başvurabilir' in full_l
    )
    if is_disabled_only and not profile.eligible_for_disabled_quota:
        checks["special_conditions_ok"] = False
        return _reject("Yalnızca engelli adaylara yönelik kadro (profilde engelli kotası kapalı).")

    is_exconvict_only = (
        "eski hükümlü" in title_l or "tmy" in title_l.split()
    ) and "engelli" not in title_l
    if is_exconvict_only and not profile.eligible_for_exconvict_quota:
        checks["special_conditions_ok"] = False
        return _reject("Yalnızca eski hükümlü / TMY adaylarına yönelik kadro.")

    # 4. Education level hard checks (Turkish KPSS & academic strict rules)
    edu = profile.education_level
    user_edu_rank = _EDUCATION_RANK.get(edu, 3)

    if (
        job.category == "akademik"
        and any(t in title_l for t in ("öğretim üyesi", "profesör", "doçent", "doktor öğretim"))
        and "araştırma görevlisi" not in title_l
        and "öğretim görevlisi" not in title_l
        and user_edu_rank < _EDUCATION_RANK["doktora"]
    ):
        checks["education_ok"] = False
        return _reject("Öğretim Üyesi kadrosu doktora/doçentlik gerektirir; eğitim düzeyiniz tutmuyor.")

    # KPSS level strict separation (in Turkey: Lisans cannot apply to KPSSP93/KPSSP94-only jobs and vice versa)
    has_p94 = "KPSSP94" in kpss_types
    has_p93 = "KPSSP93" in kpss_types
    has_lisans_kpss = any(
        c not in ("KPSSP93", "KPSSP94") for c in kpss_types
    )
    if kpss_types:
        if has_p94 and not has_p93 and not has_lisans_kpss and edu != "lise":
            checks["education_ok"] = False
            return _reject("İlan yalnızca Ortaöğretim/Lise (KPSSP94) mezunlarına açık.")
        if has_p93 and not has_p94 and not has_lisans_kpss and edu != "onlisans":
            checks["education_ok"] = False
            return _reject("İlan yalnızca Ön Lisans (KPSSP93) mezunlarına açık.")
        if has_lisans_kpss and not has_p93 and not has_p94 and user_edu_rank < _EDUCATION_RANK["lisans"]:
            checks["education_ok"] = False
            return _reject("İlan Lisans düzeyinde KPSS puanı gerektiriyor; eğitim düzeyiniz tutmuyor.")

    # 5. Insufficient text check (e.g. RSS headline only, detail API unreachable or unreadable PDF)
    if len(raw_body) < MIN_DETAIL_TEXT_CHARS:
        notes.append("İlan detay metni siteden tam çekilemedi (yalnızca başlık/kısa özet var).")
        return PrefilterResult(
            passed=False,
            hard_reject=False,
            insufficient_text=True,
            checks=checks,
            notes=notes,
            reasons_for=reasons_for,
            blocking_reasons=["İlanın detaylı şart metni çekilemedi; resmi bağlantıdan kontrol edin."],
            required_documents=required_docs,
            osym_codes=osym_code_labels,
            extracted_kpss=extracted_kpss,
            extracted_deadline=extracted_deadline,
        )

    # 6. ÖSYM Nitelik Kodu & Department / Open-Degree Gate
    matched_codes, conflicting_codes = match_osym_codes(detected_codes, profile)
    if conflicting_codes:
        conf_txt = ", ".join(f"{c.code} ({c.title})" for c in conflicting_codes[:3])
        checks["special_conditions_ok"] = False
        blocking_reasons.append(f"ÖSYM özel şart kodu profilinizle çelişiyor: {conf_txt}.")

    matched_depts: list[str] = []
    for dept in profile.departments:
        for stem in _department_stems(dept):
            if stem in full_f:
                matched_depts.append(dept)
                break

    edu_bucket = "lisans" if user_edu_rank >= _EDUCATION_RANK["lisans"] else edu
    open_phrases = _OPEN_DEGREE_PHRASES.get(edu_bucket, ())
    open_code = _OPEN_DEGREE_CODE.get(edu, "")
    has_open_degree = any(p in full_f for p in open_phrases) or any(
        c.code == open_code for c in matched_codes
    )
    has_dept_code = any(c.kind == "department" for c in matched_codes)
    matched_inc = [kw for kw in profile.include_keywords if tr_fold(kw) and tr_fold(kw) in full_f]

    if matched_depts:
        reasons_for.append(f"Bölümünüz ilanda geçiyor: {', '.join(matched_depts)}.")
    if has_dept_code:
        dc = [f"{c.code} ({c.title})" for c in matched_codes if c.kind == "department"]
        reasons_for.append(f"ÖSYM bölüm kodu eşleşti: {', '.join(dc[:3])}.")
    if has_open_degree:
        reasons_for.append("İlanda eğitim düzeyinize açık genel mezuniyet (herhangi bir bölüm / 4001-3001-2001) şartı bulunuyor.")
    if matched_inc:
        reasons_for.append(f"Aranan kelime eşleşti: {', '.join(matched_inc[:4])}.")

    # STRICT DEPARTMENT GATE: if user specified departments and NEITHER department NOR open degree NOR ÖSYM code NOR include keyword appears in full text => instant reject!
    if profile.departments and not (matched_depts or has_dept_code or has_open_degree or matched_inc):
        checks["department_ok"] = False
        blocking_reasons.append(
            f"Mezuniyet bölümünüz ({', '.join(profile.departments)}) ilan metninde geçmiyor "
            f"ve genel mezuniyet ({open_code or 'herhangi bir bölüm'}) şartı bulunmuyor."
        )

    # 7. KPSS score & threshold strict gate
    norm_user_kpss = {
        (k.upper() if k.upper().startswith("KPSS") else "KPSS" + k.upper()): v
        for k, v in profile.kpss_scores.items()
        if v and v > 0
    }
    kpss_waived = any(
        phrase in full_l
        for phrase in (
            "kpss şartı aranmaz",
            "kpss şartı aranmamak",
            "kpss puanı aranmaksızın",
            "kpss puan şartı aranma",
            "kpss puanı olmayan",
            "kpss puanı bulunmayan",
            "70 olarak dikkate alınır",
            "yetmiş olarak dikkate alınır",
            "70 (yetmiş) olarak",
        )
    )
    if kpss_types and not kpss_waived:
        if not norm_user_kpss:
            checks["kpss_ok"] = False
            blocking_reasons.append(
                f"İlan {', '.join(kpss_types[:3])} KPSS puanı gerektiriyor; profilinizde bu puan girilmemiş."
            )
        else:
            matching_kpss = [c for c in kpss_types if c in norm_user_kpss]
            if not matching_kpss:
                checks["kpss_ok"] = False
                blocking_reasons.append(
                    f"İlan {', '.join(kpss_types[:3])} puanı istiyor; profilinizde bu puan türü yok "
                    f"(sizdeki: {', '.join(norm_user_kpss.keys())})."
                )
            else:
                # Collect per-code minimum required scores (take lowest threshold for multi-position postings)
                reqs_by_code: dict[str, list[float]] = {}
                for m in _KPSS_MIN_RE.finditer(full_text):
                    code = "KPSS" + re.sub(r"\s+", "", m.group(1).upper())
                    req_val = float(m.group(2).replace(",", "."))
                    if 40.0 <= req_val <= 100.0:
                        reqs_by_code.setdefault(code, []).append(req_val)

                passed_any_kpss = False
                failed_msgs: list[str] = []
                for code in matching_kpss:
                    user_val = norm_user_kpss[code]
                    if code in reqs_by_code:
                        min_req = min(reqs_by_code[code])
                        if user_val >= min_req:
                            passed_any_kpss = True
                            reasons_for.append(f"{code} puanınız ({user_val}) taban şartı ({min_req}) karşılıyor.")
                        else:
                            failed_msgs.append(f"{code} puanınız ({user_val}) taban şartın ({min_req}) altında.")
                    else:
                        passed_any_kpss = True
                        reasons_for.append(f"{code} puan türü uyumlu.")
                if not passed_any_kpss and failed_msgs:
                    checks["kpss_ok"] = False
                    blocking_reasons.extend(failed_msgs)

    # 8. Age strict gate
    if profile.age is not None:
        age_limits = [int(m.group(1)) for m in _AGE_LIMIT_RE.finditer(full_text) if 18 <= int(m.group(1)) <= 65]
        if age_limits:
            max_allowed = max(age_limits)
            if profile.age >= max_allowed:
                checks["age_ok"] = False
                blocking_reasons.append(f"Yaş sınırı ({max_allowed} yaşını doldurmamış olmak) tutmuyor (profil yaşı: {profile.age}).")
            else:
                reasons_for.append(f"{max_allowed} yaş sınırı sağlanıyor.")

    # 9. YDS strict gate (only when posting has a single explicit mandatory minimum higher than user's YDS)
    if profile.yds_score is not None:
        yds_reqs = [int(m.group(1)) for m in _YDS_MIN_RE.finditer(full_text) if 40 <= int(m.group(1)) <= 100]
        if yds_reqs and min(yds_reqs) > profile.yds_score:
            checks["yds_ales_ok"] = False
            blocking_reasons.append(
                f"YDS/YÖKDİL taban şartı ({min(yds_reqs)}) puanınızdan ({profile.yds_score}) yüksek."
            )

    # 10. Gender single-requirement check
    only_male = ("erkek olmak" in full_l or "erkek aday" in full_l) and ("kadın olmak" not in full_l and "kadın aday" not in full_l)
    only_female = ("kadın olmak" in full_l or "kadın aday" in full_l) and ("erkek olmak" not in full_l and "erkek aday" not in full_l)
    if only_male and profile.gender == "kadin":
        checks["special_conditions_ok"] = False
        blocking_reasons.append("İlanda 'Erkek olmak' şartı bulunuyor.")
    elif only_female and profile.gender == "erkek":
        checks["special_conditions_ok"] = False
        blocking_reasons.append("İlanda 'Kadın olmak' şartı bulunuyor.")

    # 11. City strict gate (if user restricted preferred cities)
    if profile.preferred_cities:
        matched_cities = [c for c in profile.preferred_cities if tr_fold(c) in full_f]
        if matched_cities:
            reasons_for.append(f"Tercih ettiğiniz şehir eşleşti: {', '.join(matched_cities)}.")
        elif job.city and tr_fold(job.city) not in ("tum turkiye", "merkez"):
            checks["city_ok"] = False
            blocking_reasons.append(f"İlan şehri ({job.city}) şehir tercihlerinizde yok.")

    if blocking_reasons:
        return PrefilterResult(
            passed=False,
            hard_reject=True,
            checks=checks,
            notes=notes,
            reasons_for=reasons_for,
            blocking_reasons=blocking_reasons,
            required_documents=required_docs,
            osym_codes=osym_code_labels,
            extracted_kpss=extracted_kpss,
            extracted_deadline=extracted_deadline,
        )

    matched_positions_list: list[str] = list(matched_depts)
    if has_dept_code:
        for c in matched_codes:
            if c.kind == "department":
                label = f"ÖSYM {c.code} ({c.title})"
                if label not in matched_positions_list:
                    matched_positions_list.append(label)
    if has_open_degree and not matched_positions_list:
        matched_positions_list.append("Genel Mezuniyet Kadrosu")
    if matched_inc and not matched_positions_list:
        matched_positions_list.extend(matched_inc[:2])

    return PrefilterResult(
        passed=True,
        hard_reject=False,
        checks=checks,
        matched_positions=matched_positions_list,
        notes=notes,
        reasons_for=reasons_for,
        blocking_reasons=[],
        required_documents=required_docs,
        osym_codes=osym_code_labels,
        extracted_kpss=extracted_kpss,
        extracted_deadline=extracted_deadline,
    )


def build_focused_excerpt(job: JobPosting, profile: UserProfile, max_chars: int = 14000) -> str:
    """Build a compact, high-signal text excerpt for local Ollama context windows."""
    text = (job.raw_text or job.summary or job.title or "").strip()
    if len(text) <= max_chars:
        return text

    head_budget = int(max_chars * 0.42)
    head = text[:head_budget]
    remainder = text[head_budget:]

    search_terms: list[str] = []
    for dept in profile.departments:
        search_terms.extend(_department_stems(dept))
    for item in [
        *profile.include_keywords,
        *profile.preferred_cities,
        *profile.certificates_and_licenses,
        *profile.kpss_scores.keys(),
    ]:
        folded = tr_fold(item)
        if len(folded) >= 3:
            search_terms.append(folded)
            for w in folded.split():
                if len(w) >= 5:
                    search_terms.append(w)

    search_terms.extend(
        [
            "herhangi bir lisans",
            "herhangi bir on lisans",
            "4001",
            "3001",
            "2001",
            "aranan nitelik",
            "ozel sart",
            "basvuru tarih",
            "istenen belge",
            "kpss",
            "nitelik kod",
        ]
    )
    unique_terms = list(dict.fromkeys(search_terms))

    paragraphs = [p.strip() for p in re.split(r"\n{2,}|\n(?=\[\d+\])", remainder) if p.strip()]
    scored_paras: list[tuple[int, int, str]] = []
    for idx, para in enumerate(paragraphs):
        pf = tr_fold(para)
        hits = sum(3 if t in pf else 0 for t in unique_terms[:16]) + sum(
            1 for t in unique_terms[16:] if t in pf
        )
        if hits > 0:
            scored_paras.append((hits, idx, para))

    scored_paras.sort(key=lambda x: (-x[0], x[1]))

    selected: list[tuple[int, str]] = []
    used_chars = len(head) + 80
    for _hits, idx, para in scored_paras:
        chunk = para[:2000]
        if used_chars + len(chunk) + 10 > max_chars:
            continue
        selected.append((idx, chunk))
        used_chars += len(chunk) + 10

    selected.sort(key=lambda x: x[0])

    if not selected:
        return text[:max_chars]

    middle = "\n\n[... PROFİLLE İLGİLİ BÖLÜMLER ...]\n\n" + "\n\n".join(p for _, p in selected)
    return (head + middle)[:max_chars]
