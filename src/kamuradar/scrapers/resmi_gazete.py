"""Scraper for T.C. Resmî Gazete - Çeşitli İlânlar (Personel / Memur / İşçi / Akademik PDF'leri)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    extract_date_range_hints,
    extract_text_from_pdf_bytes,
    is_deadline_active,
    is_personnel_announcement,
    normalize_deadline_iso,
    parse_turkish_date,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


class ResmiGazeteScraper(BaseScraper):
    source_id = "resmi_gazete"
    display_name = "T.C. Resmî Gazete (Çeşitli İlanlar)"
    homepage_url = "https://www.resmigazete.gov.tr/"
    description = "Resmî Gazete Çeşitli İlanlar bölümündeki kamu personeli ve akademik alım PDF'leri"

    ARCHIVE_TEMPLATE = (
        "https://www.resmigazete.gov.tr/ilanlar/eskiilanlar/{year}/{month:02d}/{ymd}-4.htm"
    )

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        days = max(1, min(14, settings.resmi_gazete_days))
        max_jobs = max(1, settings.max_jobs_per_source)
        today = datetime.now()
        candidate_pdfs: list[tuple[str, str, str]] = []  # (pdf_url, anchor_label, iso_date)
        seen_urls: set[str] = set()

        with build_http_client(timeout=15.0) as client:
            for offset in range(days):
                target_day = today - timedelta(days=offset)
                ymd = target_day.strftime("%Y%m%d")
                iso_date = target_day.strftime("%Y-%m-%d")
                index_url = self.ARCHIVE_TEMPLATE.format(
                    year=target_day.year, month=target_day.month, ymd=ymd
                )
                if progress:
                    progress(f"Resmî Gazete kontrol ediliyor ({iso_date})...")

                try:
                    resp = client.get(index_url)
                except Exception:
                    continue
                if resp.status_code != 200:
                    continue

                html_text = self._decode_rg_html(resp.content)
                for pdf_url, anchor_label in self._extract_pdf_links(html_text, index_url):
                    if pdf_url not in seen_urls:
                        seen_urls.add(pdf_url)
                        candidate_pdfs.append((pdf_url, anchor_label, iso_date))

        if not candidate_pdfs:
            return []

        # Cap total PDFs inspected in one scan to stay responsive
        candidate_pdfs = candidate_pdfs[: max(max_jobs * 2, 30)]
        if progress:
            progress(f"Resmî Gazete'den {len(candidate_pdfs)} PDF inceleniyor...")

        postings: list[JobPosting] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = {
                pool.submit(
                    self._download_and_parse_pdf,
                    pdf_url,
                    label,
                    iso_date,
                    settings.enable_pdf_ocr,
                ): idx
                for idx, (pdf_url, label, iso_date) in enumerate(candidate_pdfs)
            }
            ordered_hits: list[tuple[int, JobPosting]] = []
            for fut in as_completed(futures):
                idx = futures[fut]
                try:
                    job = fut.result()
                except Exception:
                    job = None
                if job is not None:
                    if settings.hide_expired and not is_deadline_active(job.deadline_iso):
                        continue
                    ordered_hits.append((idx, job))
            ordered_hits.sort(key=lambda x: x[0])
            postings = [j for _, j in ordered_hits[:max_jobs]]

        return postings

    def _download_and_parse_pdf(
        self, pdf_url: str, anchor_label: str, iso_date: str, enable_ocr: bool = True
    ) -> JobPosting | None:
        with build_http_client(timeout=15.0) as client:
            pdf_resp = client.get(pdf_url)
            if pdf_resp.status_code != 200 or not pdf_resp.content.startswith(b"%PDF"):
                return None

        pdf_text = extract_text_from_pdf_bytes(pdf_resp.content, enable_ocr=enable_ocr)
        if not pdf_text:
            return None
        if not is_personnel_announcement(anchor_label, pdf_text):
            return None

        institution, title = self._derive_institution_and_title(anchor_label, pdf_text)
        category = classify_job_category(title, "", pdf_text)
        start_date, deadline = extract_date_range_hints(pdf_text)
        ref_date = parse_turkish_date(iso_date)
        deadline_iso = normalize_deadline_iso(deadline, reference_date=ref_date)
        ext_id = pdf_url.rsplit("/", 1)[-1]

        return JobPosting(
            source=self.source_id,
            external_id=ext_id,
            title=title,
            institution=institution,
            url=pdf_url,
            category=category,
            city="",
            published_at=iso_date,
            application_start=start_date,
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=pdf_text[:350],
            raw_text=pdf_text,
            pdf_urls=[pdf_url],
            metadata={"resmi_gazete_date": iso_date, "anchor_label": anchor_label},
        )

    @staticmethod
    def _decode_rg_html(raw_bytes: bytes) -> str:
        # Resmî Gazete Çeşitli İlanlar HTML is generated by Word with Windows-1254 encoding.
        head = raw_bytes[:1500].lower()
        if b"utf-8" in head:
            return raw_bytes.decode("utf-8", errors="replace")
        try:
            return raw_bytes.decode("cp1254", errors="replace")
        except Exception:
            return raw_bytes.decode("utf-8", errors="replace")

    @staticmethod
    def _extract_pdf_links(html_text: str, base_url: str) -> list[tuple[str, str]]:
        soup = BeautifulSoup(html_text, "lxml")
        entries: list[tuple[str, str]] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href.lower().endswith(".pdf"):
                continue
            full_url = urljoin(base_url, href)
            if full_url in seen:
                continue
            seen.add(full_url)
            label = " ".join(clean_whitespace(a.get_text(" ", strip=True)).split())
            entries.append((full_url, label))
        return entries

    @staticmethod
    def _derive_institution_and_title(anchor_label: str, pdf_text: str) -> tuple[str, str]:
        institution = anchor_label.rstrip(":; ").strip()
        # Strip trailing Turkish ablative suffixes like "Bakanlığından", "Rektörlüğünden", "Müdürlüğünden"
        lines = [ln.strip() for ln in pdf_text.splitlines() if len(ln.strip()) >= 5]
        title = ""
        for ln in lines[:8]:
            low = ln.lower()
            if any(
                k in low
                for k in (
                    "alım",
                    "alımı",
                    "sınav",
                    "duyuru",
                    "personel",
                    "öğretim",
                    "memur",
                    "işçi",
                    "uzman",
                    "müfettiş",
                    "kadro",
                )
            ):
                title = ln
                break
        if not title and lines:
            title = lines[1] if len(lines) > 1 else lines[0]
        if not institution and lines:
            institution = lines[0][:120]
        if title and institution and title.lower() == institution.lower() and len(lines) > 1:
            title = lines[1]
        return institution[:180], (title or anchor_label or "Resmî Gazete Personel İlanı")[:240]
