"""Turkish-aware text normalization, PDF/OCR extraction, Turkish date parsing, and metadata helpers."""

from __future__ import annotations

from datetime import date, datetime
import hashlib
import io
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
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

_TR_MONTHS = {
    "ocak": 1,
    "subat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "eylul": 9,
    "ekim": 10,
    "kasim": 11,
    "aralik": 12,
}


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


def is_ocr_available() -> bool:
    """Return True when both pdftoppm (poppler) and tesseract are available."""
    return bool(shutil.which("pdftoppm") and shutil.which("tesseract"))


def ocr_pdf_bytes(pdf_bytes: bytes, max_pages: int = 8) -> str:
    """Run Turkish OCR (pdftoppm + tesseract -l tur) on scanned image PDFs."""
    pdftoppm = shutil.which("pdftoppm")
    tesseract = shutil.which("tesseract")
    if not (pdftoppm and tesseract and pdf_bytes):
        return ""

    try:
        with tempfile.TemporaryDirectory(prefix="kamuradar_ocr_") as td:
            td_path = Path(td)
            pdf_file = td_path / "doc.pdf"
            pdf_file.write_bytes(pdf_bytes)
            img_prefix = td_path / "page"

            subprocess.run(
                [
                    pdftoppm,
                    "-png",
                    "-r",
                    "200",
                    "-f",
                    "1",
                    "-l",
                    str(max_pages),
                    str(pdf_file),
                    str(img_prefix),
                ],
                check=False,
                timeout=35,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            images = sorted(td_path.glob("page-*.png"))
            if not images:
                return ""

            # Check available tesseract languages once
            lang_arg = "tur+eng"
            try:
                lang_res = subprocess.run(
                    [tesseract, "--list-langs"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                langs = set(lang_res.stdout.splitlines())
                if "tur" in langs and "eng" in langs:
                    lang_arg = "tur+eng"
                elif "tur" in langs:
                    lang_arg = "tur"
                else:
                    lang_arg = "eng"
            except Exception:
                lang_arg = "tur"

            chunks: list[str] = []
            for img in images[:max_pages]:
                res = subprocess.run(
                    [tesseract, str(img), "stdout", "-l", lang_arg, "--psm", "6"],
                    capture_output=True,
                    text=True,
                    errors="replace",
                    timeout=25,
                )
                if res.returncode == 0 and res.stdout.strip():
                    chunks.append(res.stdout)
            return clean_whitespace("\n\n".join(chunks))
    except Exception:
        return ""


def extract_text_from_pdf_bytes(
    pdf_bytes: bytes,
    max_pages: int = 40,
    *,
    enable_ocr: bool = True,
) -> str:
    """Extract readable text from PDF bytes using pypdf, with automatic Turkish OCR fallback."""
    if not pdf_bytes:
        return ""
    chunks: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for page in reader.pages[:max_pages]:
            try:
                page_text = page.extract_text() or ""
            except Exception:
                page_text = ""
            if page_text.strip():
                chunks.append(page_text)
    except Exception:
        chunks = []

    extracted = clean_whitespace("\n\n".join(chunks))
    if len(extracted) < 350 and enable_ocr and is_ocr_available():
        ocr_text = ocr_pdf_bytes(pdf_bytes, max_pages=min(max_pages, 10))
        if len(ocr_text) > len(extracted):
            return ocr_text
    return extracted


# --- Turkish Date & Deadline Parsing ---

_ISO_DATE_RE = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_DMY_DATE_RE = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b")
_TR_MONTH_PATTERN = "|".join(_TR_MONTHS.keys())
_TR_TEXT_DATE_RE = re.compile(
    rf"\b(\d{{1,2}})\s+({_TR_MONTH_PATTERN})(?:\s+(\d{{4}}))?\b",
    re.IGNORECASE,
)


def parse_turkish_date(raw: str, reference_date: date | None = None) -> date | None:
    """Parse ISO, DD.MM.YYYY, or Turkish named dates like '15 Ocak 2027' or '7 Ocak'."""
    if not raw:
        return None
    ref = reference_date or date.today()
    s = raw.strip()

    # If a range like "18 Aralık - 7 Ocak" is passed, inspect the end date first
    if " - " in s or " – " in s:
        parts = re.split(r"\s*[-–]\s*", s)
        if len(parts) >= 2:
            end_dt = parse_turkish_date(parts[-1], reference_date=ref)
            if end_dt:
                return end_dt

    m_iso = _ISO_DATE_RE.search(s)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
        except ValueError:
            pass

    m_dmy = _DMY_DATE_RE.search(s)
    if m_dmy:
        try:
            return date(int(m_dmy.group(3)), int(m_dmy.group(2)), int(m_dmy.group(1)))
        except ValueError:
            pass

    folded = tr_fold(s)
    m_tr = _TR_TEXT_DATE_RE.search(folded)
    if m_tr:
        day = int(m_tr.group(1))
        month = _TR_MONTHS[m_tr.group(2)]
        year_str = m_tr.group(3)
        if year_str:
            year = int(year_str)
        else:
            # Infer year when only day+month is given (e.g. Dec announcement ending in Jan)
            year = ref.year
            if ref.month >= 10 and month <= 3:
                year = ref.year + 1
            elif ref.month <= 2 and month >= 11:
                year = ref.year - 1
        try:
            return date(year, month, day)
        except ValueError:
            pass

    return None


def normalize_deadline_iso(raw: str, reference_date: date | None = None) -> str:
    """Return canonical YYYY-MM-DD string for a deadline, or '' if unparseable."""
    dt = parse_turkish_date(raw, reference_date=reference_date)
    return dt.isoformat() if dt else ""


def is_deadline_active(deadline_iso: str, today: date | None = None) -> bool:
    """Return True if deadline is today/future (ongoing or not started yet) or unknown."""
    if not deadline_iso:
        return True
    ref = today or date.today()
    dt = parse_turkish_date(deadline_iso, reference_date=ref)
    if dt is None:
        return True
    return dt >= ref


def days_until_deadline(deadline_iso: str, today: date | None = None) -> int | None:
    if not deadline_iso:
        return None
    ref = today or date.today()
    dt = parse_turkish_date(deadline_iso, reference_date=ref)
    if dt is None:
        return None
    return (dt - ref).days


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
        "daimi / tam zamanlı",
        "büro işçisi",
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
        "merkezi yerleştirme",
        "kpss-20",
    )
    if any(t in combined for t in memur_terms):
        return "memur"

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
    re.compile(
        r"(?:son\s+başvuru\s+tarihi|bitiş\s+tarihi)[^\n]{0,20}?"
        r"(\d{1,2}\s+(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)\s+\d{4})",
        re.IGNORECASE,
    ),
)

_RANGE_PATTERN = re.compile(
    r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*[-–]\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})"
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
    sample = text[:10000]
    for pattern in (_DEADLINE_PATTERNS[0], _DEADLINE_PATTERNS[1], _DEADLINE_PATTERNS[3]):
        m = pattern.search(sample)
        if m:
            return m.group(1)
    m_range = _DEADLINE_PATTERNS[2].search(sample)
    if m_range:
        return m_range.group(2)
    return ""


def extract_date_range_hints(text: str) -> tuple[str, str]:
    """Extract (start_date, end_date) if an explicit application date range is present."""
    if not text:
        return "", ""
    m = _RANGE_PATTERN.search(text[:10000])
    if m:
        return m.group(1), m.group(2)
    return "", extract_deadline_hint(text)


_DOC_HEURISTICS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("Diploma veya Mezuniyet Belgesi (e-Devlet / Barkodlu)", ("diploma", "mezuniyet belgesi")),
    ("KPSS Sonuç Belgesi", ("kpss sonuç", "kpss puan", "kpss (b)", "kpss (a)")),
    ("YDS / YÖKDİL Yabancı Dil Belgesi", ("yds", "yökdil", "yabancı dil belgesi")),
    ("ALES Sonuç Belgesi", ("ales",)),
    ("Özgeçmiş (CV) / YÖKSİS Özgeçmiş", ("özgeçmiş", "yöksis", "cv")),
    ("SGK Hizmet Dökümü / Mesleki Tecrübe Belgesi", ("sgk hizmet", "mesleki tecrübe", "hizmet dökümü", "çalışma belgesi")),
    ("Adli Sicil Kaydı (e-Devlet)", ("adli sicil", "sabıka kaydı")),
    ("Askerlik Durum Belgesi (Erkek adaylar)", ("askerlik durum", "terhis belgesi")),
    ("Sağlık Kurulu / Heyet Raporu", ("sağlık raporu", "heyet raporu", "sağlık kurulu")),
    ("Sürücü Belgesi (Ehliyet)", ("sürücü belgesi", "ehliyet")),
    ("Vesikalık / Biyometrik Fotoğraf", ("fotoğraf",)),
    ("Sertifika / Transkript", ("sertifika", "transkript")),
    ("e-Devlet / Kariyer Kapısı Başvuru Formu", ("kariyer kapısı", "başvuru formu", "dilekçe")),
)


def extract_required_documents_heuristic(text: str) -> list[str]:
    """Extract likely required application documents from Turkish announcement text."""
    if not text:
        return []
    low = tr_lower(text[:16000])
    docs: list[str] = []
    for label, triggers in _DOC_HEURISTICS:
        if any(t in low for t in triggers):
            docs.append(label)
    return docs[:10]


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


# --- Summary Badge Extraction (Mülakat, Kontenjan, Başvuru Kanalı, Kadro Tipi) ---

_NO_INTERVIEW_PATTERNS = (
    r"yazılı\s*(?:ve/?veya)?\s*sözlü\s+sınav\s+yapılmaksızın",
    r"sözlü\s+(?:ve/?veya\s+uygulamalı\s+)?sınav\s+yapılmaksızın",
    r"sözlü\s+sınav\s+olmaksızın",
    r"mülakat\s+yapılmaksızın",
    r"mülakat\s+olmaksızın",
    r"mülakatsız",
    r"sınav\s+yapılmaksızın\s+(?:doğrudan\s+)?kpss",
    r"doğrudan\s+kpss\s+(?:\([ab]\)\s+grubu\s+)?puan\s+sıralaması",
    r"sadece\s+kpss\s+puan\s+sıralaması",
    r"merkezi\s+yerleştirme",
)

_YES_INTERVIEW_PATTERNS = (
    r"sözlü\s+sınav",
    r"mülakat",
    r"uygulamalı\s+sınav",
    r"yazılı\s+ve\s+sözlü",
    r"giriş\s+sınavı\s+sözlü",
)

_QUOTA_PATTERNS = (
    re.compile(
        r"toplam(?:da)?\s+(\d{1,5}(?:\.\d{3})?)\s*(?:\(\s*[^)]{1,40}\s*\)\s*)?"
        r"(?:adet\s+)?(?:kişi|personel|memur|işçi|kadro|pozisyon|sözleşmeli|mühendis|uzman|büro|destek|öğretim)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(\d{1,5}(?:\.\d{3})?)\s*(?:\(\s*[^)]{1,40}\s*\)\s*)?"
        r"(?:adet\s+)?(?:sözleşmeli\s+(?:bilişim\s+)?personel|sürekli\s+işçi|geçici\s+işçi|"
        r"kamu\s+işçisi|memur|zabıta\s+memuru|itfaiye\s+eri|uzman\s+yardımcısı|müfettiş\s+yardımcısı|"
        r"bilişim\s+personeli|destek\s+personeli|büro\s+personeli|mühendis|personel|işçi|kadro|pozisyon)"
        r"(?:i|ı|u|ü|in|ın|un|ün)?\s+(?:alın|alım|istihdam|atama|açıl)",
        re.IGNORECASE,
    ),
)

_NON_QUOTA_NUMBERS = {4, 375, 657, 2547, 2914, 4857, 5510, 6331, 2020, 2021, 2022, 2023, 2024, 2025, 2026, 2027, 2028}


def _parse_quota_number(raw_num: str) -> int | None:
    cleaned = raw_num.replace(".", "").strip()
    if not cleaned.isdigit():
        return None
    val = int(cleaned)
    if val <= 0 or val > 50000 or val in _NON_QUOTA_NUMBERS:
        return None
    return val


def extract_job_badges_heuristic(
    title: str,
    text: str,
    *,
    source: str = "",
    category: str = "",
) -> dict[str, str]:
    """Deterministically extract 4 summary card badges from Turkish public job text."""
    combined_title = tr_lower(title or "")
    sample = tr_lower(f"{title or ''}\n{(text or '')[:18000]}")

    # 1. Mülakat / Sözlü Sınav durumu (check explicit negation FIRST)
    interview_status = ""
    if source == "osym" or any(re.search(pat, sample) for pat in _NO_INTERVIEW_PATTERNS):
        interview_status = "yok"
    elif any(re.search(pat, sample) for pat in _YES_INTERVIEW_PATTERNS):
        interview_status = "var"

    # 2. Kontenjan sayısı
    quota_count = ""
    for pat in _QUOTA_PATTERNS:
        m = pat.search(sample)
        if m:
            num = _parse_quota_number(m.group(1))
            if num is not None:
                quota_count = f"{num} kişi"
                break

    # 3. Başvuru Kanalı
    application_channel = ""
    if source == "kariyer_kapisi" or "kariyer kapısı" in sample or "isealimkariyerkapisi" in sample:
        application_channel = "Kariyer Kapısı (e-Devlet)"
    elif source == "iskur" or "esube.iskur.gov.tr" in sample or "işkur" in sample:
        application_channel = "İŞKUR"
    elif source == "osym" or "ais.osym.gov.tr" in sample or "ösym aday işlemleri" in sample:
        application_channel = "ÖSYM (AİS)"
    elif "e-devlet" in sample or "turkiye.gov.tr" in sample:
        application_channel = "e-Devlet"
    elif "şahsen" in sample or "posta yoluyla" in sample or "iadeli taahhütlü" in sample:
        application_channel = "Şahsen / Posta"
    elif "online başvuru" in sample or "internet adresinden" in sample or "web adresinden" in sample:
        application_channel = "Kurum Web Sitesi"

    # 4. Kadro / Sözleşme Tipi
    salary_or_contract = ""
    if "375 sayılı" in sample and "bilişim" in sample:
        salary_or_contract = "375 KHK Sözleşmeli Bilişim"
    elif "4/b" in sample or "4-b" in sample or "sözleşmeli personel" in sample or category == "sozlesmeli":
        salary_or_contract = "4/B Sözleşmeli"
    elif "sürekli işçi" in sample or "4/d" in sample or "4857 sayılı" in sample:
        salary_or_contract = "4/D Sürekli İşçi"
    elif "geçici işçi" in sample or category == "isci":
        salary_or_contract = "Kamu İşçisi"
    elif "2547 sayılı" in sample or category == "akademik" or "öğretim üyesi" in combined_title or "araştırma görevlisi" in combined_title:
        salary_or_contract = "Akademik (2547)"
    elif "657 sayılı" in sample or "kadrolu" in sample or category == "memur" or "memur" in combined_title:
        salary_or_contract = "657 Kadrolu Memur"

    return {
        "interview_status": interview_status,
        "quota_count": quota_count,
        "application_channel": application_channel,
        "salary_or_contract": salary_or_contract,
    }

