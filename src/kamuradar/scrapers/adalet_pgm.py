"""Scraper for Adalet Bakanlığı Personel Genel Müdürlüğü (pgm.adalet.gov.tr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    extract_date_range_hints,
    extract_text_from_pdf_bytes,
    is_deadline_active,
    normalize_deadline_iso,
    tr_lower,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_JOB_TERMS = (
    "alım ilanı",
    "alımı ilanı",
    "personel alım",
    "mühendis alım",
    "bilişim personeli",
    "zabıt kâtibi",
    "zabıt katibi",
    "mübaşir",
    "koruma ve güvenlik",
    "destek personeli",
    "sözleşmeli",
    "memur alım",
    "işçi alım",
    "sınav ilanı",
)

_FOLLOWUP_TERMS = (
    "sonuç",
    "mülakat",
    "sözlü sınav",
    "güncelleme",
    "soru iptali",
    "ek süre",
    "düzeltme",
    "iptal",
    "tercihlerine ilişkin",
    "görev ayrımı",
    "nihai başarı",
    "yedek",
)


class AdaletPgmScraper(BaseScraper):
    source_id = "adalet_pgm"
    display_name = "Adalet Bakanlığı PGM (pgm.adalet.gov.tr)"
    homepage_url = "https://pgm.adalet.gov.tr/"
    description = "Adalet Bakanlığı zabıt katibi, mübaşir, mühendis, bilişim personeli alımları ve mülakat duyuruları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("Adalet Bakanlığı PGM ilanları taranıyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            resp.raise_for_status()
            entries = self._parse_listing(resp.text)

        limit = max(1, min(20, settings.max_jobs_per_source))
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"Adalet Bakanlığı'ndan {len(entries)} duyuru detayı okunuyor...")

        ordered: list[tuple[int, JobPosting]] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(
                    self._fetch_detail,
                    entry,
                    enable_ocr=settings.enable_pdf_ocr,
                    hide_expired=settings.hide_expired,
                ): idx
                for idx, entry in enumerate(entries)
            }
            for fut in as_completed(futs):
                idx = futs[fut]
                try:
                    posting = fut.result()
                    if posting is not None:
                        ordered.append((idx, posting))
                except Exception:
                    continue

        ordered.sort(key=lambda x: x[0])
        return [p for _, p in ordered]

    def _parse_listing(self, html_text: str) -> list[dict[str, str]]:
        soup = BeautifulSoup(html_text, "lxml")
        entries: list[dict[str, str]] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "sayfadetay" not in href.lower():
                continue
            full_url = urljoin(self.homepage_url, href)
            if full_url in seen:
                continue

            title = clean_whitespace(a.get_text(" ", strip=True))
            if len(title) < 15:
                continue
            seen.add(full_url)
            low = tr_lower(title)

            if any(k in low for k in _FOLLOWUP_TERMS):
                self.record_followup_notice(
                    title=title,
                    url=full_url,
                    institution="Adalet Bakanlığı",
                )
                if not any(w in low for w in ("alım ilanı", "alımı ilanı", "sınav ilanı")):
                    continue

            if not any(j in low for j in _JOB_TERMS):
                continue

            slug = full_url.rstrip("/").rsplit("/", 1)[-1][:100]
            entries.append(
                {
                    "external_id": f"pgm-{slug}",
                    "url": full_url,
                    "title": title[:240],
                }
            )
        return entries

    def _fetch_detail(
        self,
        entry: dict[str, str],
        *,
        enable_ocr: bool = True,
        hide_expired: bool = True,
    ) -> JobPosting | None:
        raw_text = entry["title"]
        pdf_urls: list[str] = []

        try:
            with build_http_client(timeout=25.0) as client:
                r = client.get(entry["url"], headers={"Referer": self.homepage_url})
                if r.status_code == 200:
                    soup = BeautifulSoup(r.text, "lxml")
                    for a in soup.find_all("a", href=True):
                        h = (a.get("href") or "").strip()
                        if ".pdf" in h.lower():
                            u = urljoin(entry["url"], h)
                            if u not in pdf_urls:
                                pdf_urls.append(u)
                    for noise in soup(["script", "style", "nav", "header", "footer"]):
                        noise.decompose()
                    main = (
                        soup.find("article")
                        or soup.find("main")
                        or soup.find("div", class_=re.compile("content|detail|sayfa|duyuru", re.I))
                        or soup.body
                    )
                    page_txt = clean_whitespace(main.get_text("\n")) if main else ""
                    pdf_chunks: list[str] = []
                    for pu in pdf_urls[:2]:
                        try:
                            pr = client.get(pu, timeout=20.0)
                            if pr.status_code == 200 and pr.content.startswith(b"%PDF"):
                                pt = extract_text_from_pdf_bytes(
                                    pr.content, max_pages=25, enable_ocr=enable_ocr
                                )
                                if pt:
                                    pdf_chunks.append(pt)
                        except Exception:
                            continue
                    combined = "\n\n".join(p for p in [page_txt, *pdf_chunks] if p)
                    if combined:
                        raw_text = clean_whitespace(combined)
        except Exception:
            pass

        start_date, deadline = extract_date_range_hints(raw_text)
        deadline_iso = normalize_deadline_iso(deadline)
        if hide_expired and not is_deadline_active(deadline_iso):
            return None

        category = classify_job_category(entry["title"], "Adalet Bakanlığı", raw_text)
        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution="Adalet Bakanlığı (PGM)",
            url=entry["url"],
            category=category,
            city="",
            application_start=start_date,
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=raw_text[:350],
            raw_text=raw_text,
            pdf_urls=pdf_urls[:4],
        )
