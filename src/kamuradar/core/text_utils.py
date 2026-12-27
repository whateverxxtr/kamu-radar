"""Turkish-aware text normalization, PDF text extraction, and job metadata extraction helpers."""

from __future__ import annotations

import hashlib
import io
import re
from typing import Iterable

from pypdf import PdfReader


_TR_LOWER_MAP = str.maketrans(
    {
        "I": "ı",
        "İ": "i",
        "Ç": "ç",
        "Ğ": "ğ",
        "Ö": "ö",
        "Ş": "ş",
        "Ü": "ü",
    }
)

_TR_ASCII_MAP = str.maketrans(
    {
        "ç": "c",
        "ğ": "g",
        "ı": "i",
        "i": "i",
        "ö": "o",
        "ş": "s",
        "ü": "u",
    }
)


def tr_lower(text: str) -> str:
    """Lowercase text accurately for Turkish ('İ'->'i', 'I'->'ı')."""
    if not text:
        return ""
    return text.translate(_TR_LOWER_MAP).lower().replace("\u0307", "")


def tr_fold(text: str) -> str:
    """Fold Turkish text to ASCII-friendly lowercase for tolerant matching."""
    return tr_lower(text).translate(_TR_ASCII_MAP)


def clean_whitespace(text: str) -> str:
    """Normalize excessive whitespace while keeping paragraph breaks readable."""
    if not text:
        return ""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    out: list[str] = []
    blank = False
    for line in lines:
        if not line:
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(line)
            blank = False
    return "\n".join(out).strip()


def compute_content_hash(parts: Iterable[str]) -> str:
    h = hashlib.sha256()
    for part in parts:
        h.update((part or "").encode("utf-8", errors="ignore"))
        h.update(b"\x00")
    return h.hexdigest()[:24]


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_pages: int = 40) -> str:
    """Extract readable text from PDF bytes using pypdf."""
    if not pdf_bytes:
        return ""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
    except Exception:
        return ""

    chunks: list[str] = []
    for page in reader.pages[:max_pages]:
        try:
            page_text = page.extract_text() or ""
        except Exception:
            page_text = ""
        if page_text.strip():
            chunks.append(page_text)
    return clean_whitespace("\n\n".join(chunks))


def classify_job_category(title: str, category_hint: str = "", body: str = "") -> str:
    """Classify a Turkish public posting into memur/sozlesmeli/isci/akademik/diger."""
    combined = tr_lower(f"{category_hint} {title}")
    body_head = tr_lower(body[:1500])

    akademik_terms = (
        "öğretim üyesi",
        "öğretim elemanı",
        "öğretim görevlisi",
        "araştırma görevlisi",
        "profesör",
        "doçent",
        "doktor öğretim",
        "akademik personel",
    )
    if any(t in combined for t in akademik_terms):
        return "akademik"

    isci_terms = (
        "sürekli işçi",
        "geçici işçi",
        "kamu işçisi",
        "işçi alım",
        "işçi alacaktır",
        "işçi alacak",
        "eski hükümlü",
        "engelli işçi",
    )
    if any(t in combined for t in isci_terms):
        return "isci"

    sozlesmeli_terms = (
        "sözleşmeli",
        "4/b",
        "4-b",
        "bilişim personeli",
        "destek personeli",
        "büro personeli",
    )
    if any(t in combined for t in sozlesmeli_terms):
        return "sozlesmeli"

    memur_terms = (
        "memur",
        "uzman yardımc",
        "müfettiş yardımc",
        "kontrolör",
        "denetmen",
        "kaymakam",
        "hakim",
        "savcı",
        "zabıta",
        "itfaiye",
        "kadrolu",
        "657 sayılı",
    )
    if any(t in combined for t in memur_terms):
        return "memur"

    # Fallback check in body
    if any(t in body_head for t in akademik_terms):
        return "akademik"
    if any(t in body_head for t in isci_terms):
        return "isci"
    if any(t in body_head for t in ("4/b", "sözleşmeli personel")):
        return "sozlesmeli"
    if "memur" in body_head or "uzman yardımc" in body_head:
        return "memur"
    return "diger"


_PERSONNEL_POSITIVE_TERMS = (
    "personel alım",
    "personel alımı",
    "memur alım",
    "sözleşmeli personel",
    "sürekli işçi",
    "geçici işçi",
    "işçi alım",
    "öğretim üyesi",
    "öğretim elemanı",
    "öğretim görevlisi",
    "araştırma görevlisi",
    "uzman yardımc",
    "müfettiş yardımc",
    "kontrolör",
    "denetmen yardımc",
    "bilişim personeli",
    "giriş sınavı",
    "kpss",
    "657 sayılı",
    "istihdam edilmek üzere",
    "kadroya atama",
    "kadro açılmıştır",
    "alınacaktır",
    "alım ilanı",
    "sınav duyurusu",
    "zabıt katibi",
    "zabıta memuru",
    "itfaiye eri",
)

_PERSONNEL_NEGATIVE_TERMS = (
    "yatırım alanı ilanı",
    "ihale ilanı",
    "gayrimenkul satış",
    "icra dairesi",
    "iflas müdürlüğü",
    "kamulaştırma",
    "konkordato",
    "imar planı",
)


def is_personnel_announcement(title: str, text: str) -> bool:
    """Filter out non-HR announcements (e.g. tenders, zoning, investment areas) from Resmi Gazete."""
    haystack = tr_lower(f"{title}\n{text[:4000]}")
    pos_hits = sum(1 for term in _PERSONNEL_POSITIVE_TERMS if term in haystack)
    if pos_hits >= 2:
        return True
    if pos_hits == 1:
        if any(neg in haystack[:1200] for neg in _PERSONNEL_NEGATIVE_TERMS):
            return False
        return True
    return False


_KPSS_PATTERN = re.compile(
    r"\b(?:KPSS\s*-?\s*)?(P\s*\d{1,3})\b",
    re.IGNORECASE,
)

_DEADLINE_PATTERNS = (
    re.compile(
        r"(?:son\s+başvuru\s+tarihi|başvuru\s+bitiş(?:\s+tarihi)?)"
        r"[^\d]{0,30}(\d{1,2}[./-]\d{1,2}[./-]\d{4})",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*(?:tarihine\s+kadar|günü\s+mesai\s+bitimine\s+kadar|kadar)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*[-–]\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})",
        re.IGNORECASE,
    ),
)


def extract_kpss_types(text: str) -> list[str]:
    """Extract normalized KPSS score types like KPSSP3, KPSSP93, KPSSP94."""
    if not text:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for m in _KPSS_PATTERN.finditer(text):
        code = "KPSS" + re.sub(r"\s+", "", m.group(1).upper())
        if code not in seen:
            seen.add(code)
            found.append(code)
    return found


def extract_deadline_hint(text: str) -> str:
    """Try to extract an application deadline date string from Turkish announcement text."""
    if not text:
        return ""
    sample = text[:8000]
    for pattern in _DEADLINE_PATTERNS[:2]:
        m = pattern.search(sample)
        if m:
            return m.group(1)
    m_range = _DEADLINE_PATTERNS[2].search(sample)
    if m_range:
        return m_range.group(2)
    return ""


def parse_csv_items(raw: str) -> list[str]:
    """Split comma/newline/semicolon separated strings into clean deduplicated items."""
    items: list[str] = []
    seen: set[str] = set()
    for part in re.split(r"[,;\n]+", raw or ""):
        cleaned = part.strip()
        if cleaned and tr_lower(cleaned) not in seen:
            seen.add(tr_lower(cleaned))
            items.append(cleaned)
    return items
