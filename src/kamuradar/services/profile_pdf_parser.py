"""Automatic UserProfile extraction from ÖSYM KPSS/ALES/YDS and e-Devlet graduation PDFs."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from kamuradar.core.models import UserProfile
from kamuradar.core.text_utils import (
    extract_text_from_pdf_bytes,
    tr_fold,
    tr_lower,
)


@dataclass
class ProfileImportResult:
    full_name: str = ""
    education_level: str = ""
    departments: list[str] = field(default_factory=list)
    kpss_scores: dict[str, float] = field(default_factory=dict)
    ales_score: float | None = None
    yds_score: float | None = None
    birth_year: int | None = None
    detected_doc_types: list[str] = field(default_factory=list)
    raw_text_length: int = 0

    def has_any_data(self) -> bool:
        return bool(
            self.full_name
            or self.education_level
            or self.departments
            or self.kpss_scores
            or self.ales_score is not None
            or self.yds_score is not None
            or self.birth_year is not None
        )


_KPSS_SCORE_RE = re.compile(
    r"\b(?:KPSS\s*-?\s*)?P\s*(\d{1,3})\b[^\n\d]{0,24}(\d{2,3}[.,]\d{1,5})\b",
    re.IGNORECASE,
)

_BIRTH_DATE_RE = re.compile(
    r"(?:doğum\s+tarihi|dogum\s+tarihi)\s*[:\-]?\s*(?:\d{1,2}[./-]\d{1,2}[./-])?(19[5-9]\d|20[0-2]\d)\b",
    re.IGNORECASE,
)

_FULL_NAME_RE = re.compile(
    r"(?:adı\s+ve\s+soyadı|adı\s+soyadı|adi\s+soyadi)\s*[:\-]\s*([^\n]{3,60})",
    re.IGNORECASE,
)

_FIRST_NAME_RE = re.compile(r"(?:^|\n)\s*ad[ıi]\s*[:\-]\s*([A-Za-zÇĞİÖŞÜçğıöşü ]{2,35})", re.IGNORECASE)
_LAST_NAME_RE = re.compile(r"(?:^|\n)\s*soyad[ıi]\s*[:\-]\s*([A-Za-zÇĞİÖŞÜçğıöşü ]{2,35})", re.IGNORECASE)

_DEPT_LABEL_RE = re.compile(
    r"(?:program\s*/\s*bölüm|program\s+adı|programı|bölümü|bölüm\s+adı|bölüm|mezuniyet\s+alanı|anabilim\s+dalı|alan\s*/\s*dal)"
    r"\s*[:\-]\s*([^\n]{3,90})",
    re.IGNORECASE,
)

_ALES_SCORE_RE = re.compile(
    r"(?:sayısal|sayisal|eşit\s+ağırlık|esit\s+agirlik|sözel|sozel|ales(?:\s+puanı)?)"
    r"[^\n\d]{0,25}(\d{2,3}[.,]\d{1,5})\b",
    re.IGNORECASE,
)

_YDS_EXPLICIT_RE = re.compile(
    r"\b(?:yds|e-yds|yökdil|yokdil|yabancı\s+dil\s+puanı)\b"
    r"[^\n\d]{0,25}(\d{2,3}[.,]\d{1,5})\b",
    re.IGNORECASE,
)

_YDS_GENERIC_RE = re.compile(
    r"(?:sınav\s+puanı|puanı|puan)"
    r"[^\n\d]{0,25}(\d{2,3}[.,]\d{1,5})\b",
    re.IGNORECASE,
)


def _tr_title_case(raw: str) -> str:
    """Title-case Turkish uppercase words cleanly (e.g. 'BİLGİSAYAR MÜHENDİSLİĞİ' -> 'Bilgisayar Mühendisliği')."""
    words = re.sub(r"\s+", " ", raw.strip()).split(" ")
    out: list[str] = []
    for w in words:
        if not w:
            continue
        low = tr_lower(w)
        if low in ("ve", "ile", "veya"):
            out.append(low)
            continue
        first = low[0]
        upper_first = {"i": "İ", "ı": "I", "ç": "Ç", "ğ": "Ğ", "ö": "Ö", "ş": "Ş", "ü": "Ü"}.get(
            first, first.upper()
        )
        out.append(upper_first + low[1:])
    return " ".join(out)


def _clean_department_name(raw: str) -> str:
    cleaned = re.sub(r"\([^)]{1,40}\)", "", raw or "")
    cleaned = re.sub(r"\b(örgün\s+öğretim|ikinci\s+öğretim|ingilizce|türkçe|tezsiz|tezli|bölümü|programı|fakültesi)\b", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*[-/|,;:]+\s*$", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) < 3 or cleaned.isdigit():
        return ""
    return _tr_title_case(cleaned)


def _parse_float_score(raw: str, *, min_val: float = 35.0, max_val: float = 100.0) -> float | None:
    try:
        val = float(raw.replace(",", "."))
    except ValueError:
        return None
    if min_val <= val <= max_val:
        return round(val, 2)
    return None


def parse_profile_from_text(text: str) -> ProfileImportResult:
    """Parse ÖSYM exam score sheets and e-Devlet graduation certificates from extracted text."""
    res = ProfileImportResult(raw_text_length=len(text or ""))
    if not text or len(text.strip()) < 10:
        return res

    folded = tr_fold(text)

    # 1. Detect document types
    is_kpss = "kpss" in folded or bool(re.search(r"\bkpssp\d{1,3}\b", folded))
    is_ales = "ales" in folded or "akademik personel ve lisansustu" in folded
    is_yds = any(k in folded for k in ("yds", "yokdil", "e-yds", "yabanci dil bilgisi"))
    is_grad = any(
        k in folded
        for k in (
            "mezuniyet belgesi",
            "mezun belgesi",
            "yuksekogretim mezun",
            "diploma",
            "ogrenim duzeyi",
            "mezuniyet tarihi",
        )
    )

    if is_kpss:
        res.detected_doc_types.append("ÖSYM KPSS Sonuç Belgesi")
    if is_ales:
        res.detected_doc_types.append("ÖSYM ALES Sonuç Belgesi")
    if is_yds:
        res.detected_doc_types.append("YDS / YÖKDİL Sonuç Belgesi")
    if is_grad:
        res.detected_doc_types.append("e-Devlet / Mezuniyet Belgesi")

    # 2. Extract KPSS scores (KPSSP1..KPSSP121)
    if is_kpss or "puan turu" in folded or "kpssp" in folded:
        for m in _KPSS_SCORE_RE.finditer(text):
            p_num = int(m.group(1))
            if not (1 <= p_num <= 125):
                continue
            score = _parse_float_score(m.group(2), min_val=30.0, max_val=100.0)
            if score is None:
                continue
            code = f"KPSSP{p_num}"
            # Keep highest if mentioned multiple times
            if code not in res.kpss_scores or score > res.kpss_scores[code]:
                res.kpss_scores[code] = score

    # 3. Extract ALES score
    if is_ales:
        ales_vals: list[float] = []
        for m in _ALES_SCORE_RE.finditer(text):
            score = _parse_float_score(m.group(1), min_val=40.0, max_val=100.0)
            if score is not None:
                ales_vals.append(score)
        if ales_vals:
            res.ales_score = max(ales_vals)

    # 4. Extract YDS / YÖKDİL score (prefer explicit labels; only use generic fallback on standalone YDS sheets)
    if is_yds:
        yds_vals: list[float] = []
        for m in _YDS_EXPLICIT_RE.finditer(text):
            score = _parse_float_score(m.group(1), min_val=20.0, max_val=100.0)
            if score is not None:
                yds_vals.append(score)
        if not yds_vals and not is_ales and not is_kpss:
            for m in _YDS_GENERIC_RE.finditer(text):
                score = _parse_float_score(m.group(1), min_val=20.0, max_val=100.0)
                if score is not None:
                    yds_vals.append(score)
        if yds_vals:
            res.yds_score = max(yds_vals)

    # 5. Extract full name
    m_name = _FULL_NAME_RE.search(text)
    if m_name:
        candidate = re.split(r"\s{2,}|\t|\b(?:T\.?C\.?|DOĞUM|DOGUM|BABA|ANNE)\b", m_name.group(1), maxsplit=1, flags=re.IGNORECASE)[0]
        candidate = re.sub(r"[^A-Za-zÇĞİÖŞÜçğıöşü ]", "", candidate).strip()
        if 3 <= len(candidate) <= 50:
            res.full_name = _tr_title_case(candidate)
    else:
        m_first = _FIRST_NAME_RE.search(text)
        m_last = _LAST_NAME_RE.search(text)
        if m_first and m_last:
            combined = f"{m_first.group(1).strip()} {m_last.group(1).strip()}"
            if 3 <= len(combined) <= 50:
                res.full_name = _tr_title_case(combined)

    # 6. Extract birth year
    m_birth = _BIRTH_DATE_RE.search(text)
    if m_birth:
        res.birth_year = int(m_birth.group(1))

    # 7. Extract education level
    if is_grad or "mezuniyet" in folded or "ogrenim" in folded:
        if "doktora" in folded:
            res.education_level = "doktora"
        elif "yuksek lisans" in folded:
            res.education_level = "yuksek_lisans"
        elif "on lisans" in folded or "onlisans" in folded:
            res.education_level = "onlisans"
        elif "lisans" in folded:
            res.education_level = "lisans"
        elif "ortaogretim" in folded or "lise" in folded:
            res.education_level = "lise"

    # Fallback education level inference from KPSS score type
    if not res.education_level and res.kpss_scores:
        if "KPSSP94" in res.kpss_scores and "KPSSP3" not in res.kpss_scores and "KPSSP93" not in res.kpss_scores:
            res.education_level = "lise"
        elif "KPSSP93" in res.kpss_scores and "KPSSP3" not in res.kpss_scores:
            res.education_level = "onlisans"
        elif any(k in res.kpss_scores for k in ("KPSSP3", "KPSSP1", "KPSSP2", "KPSSP10", "KPSSP48")):
            res.education_level = "lisans"

    # 8. Extract graduation department(s)
    seen_depts: set[str] = set()
    for m in _DEPT_LABEL_RE.finditer(text):
        raw_dept = re.split(r"\s{3,}|\t|\b(?:FAKÜLTESİ|FAKULTESI|ÜNİVERSİTESİ|UNIVERSITESI|MEZUNİYET|DERECE|NOT)\b", m.group(1), maxsplit=1, flags=re.IGNORECASE)[0]
        dept = _clean_department_name(raw_dept)
        if dept and tr_fold(dept) not in seen_depts:
            # Skip generic false positives like "Lisans" alone
            if tr_fold(dept) not in ("lisans", "on lisans", "onlisans", "yuksek lisans", "doktora", "ortaogretim", "lise"):
                seen_depts.add(tr_fold(dept))
                res.departments.append(dept)

    return res


def parse_profile_from_pdf(
    pdf_source: Path | str | bytes,
    *,
    enable_ocr: bool = True,
) -> ProfileImportResult:
    """Read a PDF file path or raw bytes and extract profile fields (with OCR fallback)."""
    if isinstance(pdf_source, (bytes, bytearray)):
        pdf_bytes = bytes(pdf_source)
    else:
        path = Path(pdf_source)
        if not path.exists():
            raise FileNotFoundError(f"PDF bulunamadı: {path}")
        pdf_bytes = path.read_bytes()

    text = extract_text_from_pdf_bytes(pdf_bytes, max_pages=10, enable_ocr=enable_ocr)
    return parse_profile_from_text(text)


def merge_into_profile(
    existing: UserProfile,
    parsed: ProfileImportResult,
) -> tuple[UserProfile, list[str]]:
    """Merge extracted PDF fields into an existing UserProfile without wiping unrelated preferences."""
    merged = UserProfile.from_dict(existing.to_dict())
    changes: list[str] = []

    if parsed.full_name and not merged.full_name:
        merged.full_name = parsed.full_name
        changes.append(f"Ad: {parsed.full_name}")

    if parsed.education_level:
        merged.education_level = parsed.education_level
        changes.append(f"Eğitim: {parsed.education_level}")

    if parsed.departments:
        existing_fold = {tr_fold(d) for d in merged.departments}
        added: list[str] = []
        for dept in parsed.departments:
            if tr_fold(dept) not in existing_fold:
                merged.departments.append(dept)
                existing_fold.add(tr_fold(dept))
                added.append(dept)
        if added:
            changes.append(f"Bölüm: {', '.join(added)}")

    if parsed.kpss_scores:
        for code, score in parsed.kpss_scores.items():
            merged.kpss_scores[code] = score
        summary_scores = ", ".join(f"{k}={v:.2f}" for k, v in sorted(parsed.kpss_scores.items())[:5])
        changes.append(f"KPSS: {summary_scores}")

    if parsed.ales_score is not None:
        merged.ales_score = parsed.ales_score
        changes.append(f"ALES: {parsed.ales_score:.2f}")

    if parsed.yds_score is not None:
        merged.yds_score = parsed.yds_score
        changes.append(f"YDS/YÖKDİL: {parsed.yds_score:.2f}")

    if parsed.birth_year is not None:
        merged.birth_year = parsed.birth_year
        changes.append(f"Doğum Yılı: {parsed.birth_year}")

    return merged, changes
