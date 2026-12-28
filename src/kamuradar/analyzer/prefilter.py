"""Fast deterministic Turkish pre-filter (including ÖSYM nitelik kodları) and focused excerpt builder."""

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


@dataclass
class PrefilterResult:
    score: int  # 0-100
    hard_reject: bool = False
    verdict_hint: str = "belirsiz"
    notes: list[str] = field(default_factory=list)
    reasons_for: list[str] = field(default_factory=list)
    reasons_against: list[str] = field(default_factory=list)
    required_documents: list[str] = field(default_factory=list)
    osym_codes: list[str] = field(default_factory=list)
    extracted_kpss: str = ""
    extracted_deadline: str = ""


_AGE_LIMIT_RE = re.compile(
    r"(\d{2})\s*(?:\([^)]+\))?\s*yaşını\s+doldurmamış\s+olmak",
    re.IGNORECASE,
)

_KPSS_MIN_RE = re.compile(
    r"(?:KPSS\s*-?\s*)?(P\s*\d{1,3})[^\n.]{0,55}?(?:en\s+az|asgari|taban)\s*(\d{2}(?:[.,]\d+)?)",
    re.IGNORECASE,
)

_MIN_SCORE_GENERIC_RE = re.compile(
    r"(?:kpss)[^\n.]{0,60}?(?:en\s+az|asgari)\s*(\d{2}(?:[.,]\d+)?)\s*puan",
    re.IGNORECASE,
)

_EDUCATION_RANK = {
    "lise": 1,
    "onlisans": 2,
    "lisans": 3,
    "yuksek_lisans": 4,
    "doktora": 5,
}


def run_prefilter(job: JobPosting, profile: UserProfile) -> PrefilterResult:
    """Quick rule-based screening including ÖSYM qualification codes before Ollama analysis."""
    title_l = tr_lower(job.title)
    title_f = tr_fold(job.title)
    full_text = f"{job.institution}\n{job.title}\n{job.city}\n{job.raw_text}"
    full_l = tr_lower(full_text)
    full_f = tr_fold(full_text)

    score = 50
    hard_reject = False
    notes: list[str] = []
    reasons_for: list[str] = []
    reasons_against: list[str] = []

    kpss_types = extract_kpss_types(full_text)
    extracted_kpss = ", ".join(kpss_types[:6])
    extracted_deadline = job.deadline or extract_deadline_hint(full_text)
    required_docs = extract_required_documents_heuristic(full_text)

    # Extract & match ÖSYM qualification codes
    detected_codes = extract_osym_codes(full_text)
    osym_code_labels = [f"{c.code} — {c.title}" for c in detected_codes]

    # 1. Category preference check
    if profile.target_categories and job.category not in profile.target_categories:
        cat_label = CATEGORY_NAME_MAP.get(job.category, job.category)
        reasons_against.append(f"Kadro türü ({cat_label}) takip tercihlerinizde kapalı.")
        notes.append(f"Kategori dışlandı: {cat_label}")
        return PrefilterResult(
            score=5,
            hard_reject=True,
            verdict_hint="uygun_degil",
            notes=notes,
            reasons_against=reasons_against,
            required_documents=required_docs,
            osym_codes=osym_code_labels,
            extracted_kpss=extracted_kpss,
            extracted_deadline=extracted_deadline,
        )

    # 2. Exclude keywords check (title match => hard reject)
    for kw in profile.exclude_keywords:
        kw_f = tr_fold(kw)
        if not kw_f:
            continue
        if kw_f in title_f:
            reasons_against.append(f"Başlık hariç tutulan kelimeyi içeriyor: '{kw}'.")
            notes.append(f"Hariç kelime: {kw}")
            return PrefilterResult(
                score=5,
                hard_reject=True,
                verdict_hint="uygun_degil",
                notes=notes,
                reasons_against=reasons_against,
                required_documents=required_docs,
                osym_codes=osym_code_labels,
                extracted_kpss=extracted_kpss,
                extracted_deadline=extracted_deadline,
            )

    # 3. Academic faculty hard-check for non-PhD users
    user_edu_rank = _EDUCATION_RANK.get(profile.education_level, 3)
    if (
        job.category == "akademik"
        and any(t in title_l for t in ("öğretim üyesi", "profesör", "doçent", "doktor öğretim"))
        and "araştırma görevlisi" not in title_l
        and "öğretim görevlisi" not in title_l
        and user_edu_rank < _EDUCATION_RANK["doktora"]
    ):
        reasons_against.append(
            "Öğretim üyesi alımı doktora/doçentlik düzeyi gerektirir; profil eğitim düzeyi düşük."
        )
        notes.append("Eğitim düzeyi uyumsuz (Öğretim Üyesi)")
        return PrefilterResult(
            score=10,
            hard_reject=True,
            verdict_hint="uygun_degil",
            notes=notes,
            reasons_against=reasons_against,
            required_documents=required_docs,
            osym_codes=osym_code_labels,
            extracted_kpss=extracted_kpss,
            extracted_deadline=extracted_deadline,
        )

    # 4. ÖSYM Nitelik Kodu matching
    if detected_codes:
        matched_codes, conflicting_codes = match_osym_codes(detected_codes, profile)
        if matched_codes:
            score += min(20, 10 + 4 * len(matched_codes))
            code_txt = ", ".join(f"{c.code} ({c.title})" for c in matched_codes[:4])
            reasons_for.append(f"ÖSYM nitelik kodu eşleşti: {code_txt}.")
            notes.append(f"ÖSYM kodu eşleşti: {', '.join(c.code for c in matched_codes[:5])}")
        if conflicting_codes:
            score -= 18
            conf_txt = ", ".join(f"{c.code} ({c.title})" for c in conflicting_codes[:3])
            reasons_against.append(f"ÖSYM özel şart kodu uyumsuz: {conf_txt}.")

    # 5. Department & include keyword matches
    matched_depts: list[str] = []
    for dept in profile.departments:
        df = tr_fold(dept)
        if df and df in full_f:
            matched_depts.append(dept)
    if matched_depts:
        score += 22
        reasons_for.append(f"Mezuniyet bölümü ilanda geçiyor: {', '.join(matched_depts)}.")
        notes.append(f"Bölüm eşleşmesi: {', '.join(matched_depts)}")
    elif profile.departments and len(job.raw_text) > 500:
        tokens = [t for d in profile.departments for t in tr_fold(d).split() if len(t) >= 5]
        partial = [t for t in set(tokens) if t in full_f]
        if partial:
            score += 8
            notes.append(f"Kısmi alan eşleşmesi: {', '.join(partial[:3])}")
        else:
            score -= 12
            notes.append("Mezuniyet bölümü ilan metninde doğrudan bulunamadı")

    matched_inc: list[str] = []
    for kw in profile.include_keywords:
        kf = tr_fold(kw)
        if kf and kf in full_f:
            matched_inc.append(kw)
    if matched_inc:
        score += 15
        reasons_for.append(f"Aranan anahtar kelimeler eşleşti: {', '.join(matched_inc[:4])}.")
        notes.append(f"Anahtar kelime: {', '.join(matched_inc[:4])}")

    # 6. KPSS type & minimum score check
    if profile.kpss_scores and kpss_types:
        norm_user_kpss = {
            (k.upper() if k.upper().startswith("KPSS") else "KPSS" + k.upper()): v
            for k, v in profile.kpss_scores.items()
            if v and v > 0
        }
        matching_codes = [c for c in kpss_types if c in norm_user_kpss]
        if matching_codes:
            score += 10
            reasons_for.append(f"KPSS puan türü uyumlu: {', '.join(matching_codes)}.")
            for m in _KPSS_MIN_RE.finditer(full_text):
                code = "KPSS" + re.sub(r"\s+", "", m.group(1).upper())
                req_val = float(m.group(2).replace(",", "."))
                if code in norm_user_kpss:
                    user_val = norm_user_kpss[code]
                    if user_val >= req_val:
                        score += 8
                        reasons_for.append(f"{code} puanınız ({user_val}) taban şartı ({req_val}) karşılıyor.")
                    else:
                        score -= 22
                        reasons_against.append(f"{code} puanınız ({user_val}) taban şartın ({req_val}) altında.")
                    break
        else:
            score -= 10
            notes.append(f"İlan KPSS türleri ({', '.join(kpss_types[:3])}) profildekilerden farklı")
    elif profile.kpss_scores:
        m_gen = _MIN_SCORE_GENERIC_RE.search(full_text)
        if m_gen:
            req_val = float(m_gen.group(1).replace(",", "."))
            max_user = max((v for v in profile.kpss_scores.values() if v), default=0.0)
            if max_user >= req_val:
                score += 5
            elif max_user > 0:
                score -= 15
                reasons_against.append(f"KPSS taban puanı ({req_val}) mevcut puanınızdan yüksek görünüyor.")

    # 7. Age check
    if profile.age is not None:
        m_age = _AGE_LIMIT_RE.search(full_text)
        if m_age:
            limit_age = int(m_age.group(1))
            if profile.age >= limit_age:
                score -= 25
                reasons_against.append(f"İlanda {limit_age} yaş sınırı var (profil yaşı: {profile.age}).")
                notes.append(f"Yaş sınırı riski: <{limit_age}")
            else:
                score += 5
                reasons_for.append(f"{limit_age} yaş şartı sağlanıyor.")

    # 8. City check
    if profile.preferred_cities:
        matched_cities = [c for c in profile.preferred_cities if tr_fold(c) in full_f]
        if matched_cities:
            score += 10
            reasons_for.append(f"Tercih edilen şehir eşleşti: {', '.join(matched_cities)}.")
        elif job.city and tr_fold(job.city) != "tum turkiye":
            score -= 14
            reasons_against.append(f"İlan şehri ({job.city}) tercih listenizde değil.")

    # 9. Education level mention heuristic
    if profile.education_level == "lise" and "ortaöğretim" in full_l:
        score += 6
    elif profile.education_level == "onlisans" and ("ön lisans" in full_l or "önlisans" in full_l):
        score += 6
    elif profile.education_level in ("lisans", "yuksek_lisans", "doktora") and "lisans" in full_l:
        score += 6

    score = max(0, min(100, score))
    if score >= 75:
        verdict_hint = "uygun"
    elif score >= 52:
        verdict_hint = "kismen_uygun"
    elif score >= 35:
        verdict_hint = "belirsiz"
    else:
        verdict_hint = "uygun_degil"

    return PrefilterResult(
        score=score,
        hard_reject=hard_reject,
        verdict_hint=verdict_hint,
        notes=notes,
        reasons_for=reasons_for,
        reasons_against=reasons_against,
        required_documents=required_docs,
        osym_codes=osym_code_labels,
        extracted_kpss=extracted_kpss,
        extracted_deadline=extracted_deadline,
    )


def build_focused_excerpt(job: JobPosting, profile: UserProfile, max_chars: int = 12000) -> str:
    """Build a compact, high-signal text excerpt for local Ollama context windows."""
    text = (job.raw_text or job.summary or job.title or "").strip()
    if len(text) <= max_chars:
        return text

    head_budget = int(max_chars * 0.45)
    head = text[:head_budget]
    remainder = text[head_budget:]

    search_terms: list[str] = []
    for item in [
        *profile.departments,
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

    search_terms.extend(["aranan nitelik", "ozel sart", "basvuru tarih", "istenen belge", "kpss", "nitelik kod"])
    unique_terms = list(dict.fromkeys(search_terms))

    paragraphs = [p.strip() for p in re.split(r"\n{2,}|\n(?=\[\d+\])", remainder) if p.strip()]
    scored_paras: list[tuple[int, int, str]] = []
    for idx, para in enumerate(paragraphs):
        pf = tr_fold(para)
        hits = sum(2 if t in pf else 0 for t in unique_terms[:15]) + sum(
            1 for t in unique_terms[15:] if t in pf
        )
        if hits > 0:
            scored_paras.append((hits, idx, para))

    scored_paras.sort(key=lambda x: (-x[0], x[1]))

    selected: list[tuple[int, str]] = []
    used_chars = len(head) + 80
    for _hits, idx, para in scored_paras:
        chunk = para[:1800]
        if used_chars + len(chunk) + 10 > max_chars:
            continue
        selected.append((idx, chunk))
        used_chars += len(chunk) + 10

    selected.sort(key=lambda x: x[0])

    if not selected:
        return text[:max_chars]

    middle = "\n\n[... PROFİLLE İLGİLİ BÖLÜMLER ...]\n\n" + "\n\n".join(p for _, p in selected)
    return (head + middle)[:max_chars]
