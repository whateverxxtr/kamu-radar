"""Scraper for YÖK Personel Dairesi & Akademik Duyurular (personel.yok.gov.tr)."""

from __future__ import annotations

from datetime import date, timedelta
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
    parse_turkish_date,
    tr_lower,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_YOK_RELEVANT_TERMS = (
    "alım ilanı",
    "personel alım",
    "bilişim personeli",
    "öğretim üyesi",
    "öğretim elemanı",
    "öğretim görevlisi",
    "araştırma görevlisi",
    "başvuru",
    "kontenjan",
    "kadro",
    "sınav",
)

_YOK_SKIP_TERMS = (
    "sonuçları",
    "ön değerlendirme",
    "sözlü sınav tarihleri",
    "yedek aday",
    "mülakat",
)

_TRAILING_DATE_RE = re.compile(r"(\d{2}\.\d{2}\.\d{4})\s*$")


class YokAkademikScraper(BaseScraper):
    source_id = "yok_akademik"
    display_name = "YÖK Akademik & Personel Duyuruları"
    homepage_url = "https://personel.yok.gov.tr/tr/announcements-all"
    main_announcements_url = "https://www.yok.gov.tr/tr/announcements"
    description = "Yükseköğretim Kurulu (YÖK) personel, akademik ve münhal kadro duyuruları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("YÖK personel ve akademik duyuruları taranıyor...")

        entries: list[dict] = []
        seen_urls: set[str] = set()
        with build_http_client(timeout=20.0) as client:
            for list_url in (self.homepage_url, self.main_announcements_url):
                try:
                    resp = client.get(list_url)
                    if resp.status_code == 200:
                        for item in self._parse_listing(resp.text, base_url=list_url):
                            if item["url"] not in seen_urls:
                                seen_urls.add(item["url"])
                                entries.append(item)
                except Exception:
                    continue

            cutoff = date.today() - timedelta(days=90)
            recent = [
                e for e in entries
                if not e["published_date"] or e["published_date"] >= cutoff
            ]
            recent = recent[: max(1, min(20, settings.max_jobs_per_source))]

            postings: list[JobPosting] = []
            for entry in recent:
                detail_text = entry["title"]
                pdf_urls: list[str] = []
                try:
                    det = client.get(entry["url"], timeout=12.0)
                    if det.status_code == 200:
                        soup = BeautifulSoup(det.text, "lxml")
                        for a in soup.find_all("a", href=True):
                            if ".pdf" in a["href"].lower():
                                pdf_urls.append(urljoin(entry["url"], a["href"].strip()))
                        for noise in soup(["script", "style", "nav", "header", "footer"]):
                            noise.decompose()
                        main = soup.find("main") or soup.find("article") or soup.body
                        if main:
                            detail_text = clean_whitespace(main.get_text("\n"))
                        # Extract first PDF attachment if present
                        if pdf_urls:
                            try:
                                pr = client.get(pdf_urls[0], timeout=12.0)
                                if pr.status_code == 200 and pr.content.startswith(b"%PDF"):
                                    ptxt = extract_text_from_pdf_bytes(
                                        pr.content, enable_ocr=settings.enable_pdf_ocr
                                    )
                                    if ptxt:
                                        detail_text = f"{detail_text}\n\n{ptxt}"
                            except Exception:
                                pass
                except Exception:
                    pass

                start_date, deadline = extract_date_range_hints(detail_text)
                deadline_iso = normalize_deadline_iso(deadline, reference_date=entry["published_date"])
                if settings.hide_expired and not is_deadline_active(deadline_iso):
                    continue

                category = classify_job_category(entry["title"], "Akademik", detail_text)
                ext_id = entry["url"].rstrip("/").rsplit("/", 1)[-1]
                postings.append(
                    JobPosting(
                        source=self.source_id,
                        external_id=ext_id,
                        title=entry["title"],
                        institution="Yükseköğretim Kurulu (YÖK)",
                        url=entry["url"],
                        category=category,
                        city="Ankara",
                        published_at=entry["published_iso"],
                        application_start=start_date,
                        deadline=deadline,
                        deadline_iso=deadline_iso,
                        summary=detail_text[:350],
                        raw_text=detail_text,
                        pdf_urls=pdf_urls[:4],
                    )
                )

            return postings

    def _parse_listing(self, html_text: str, *, base_url: str | None = None) -> list[dict]:
        soup = BeautifulSoup(html_text, "lxml")
        base = base_url or self.homepage_url
        entries: list[dict] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "announcements-detail" not in href and "/announcements/" not in href:
                continue
            full_url = urljoin(base, href)
            if full_url in seen:
                continue

            raw_txt = " ".join(a.get_text(" ", strip=True).split())
            if len(raw_txt) < 15:
                continue
            low = tr_lower(raw_txt)
            if any(sk in low for sk in _YOK_SKIP_TERMS):
                self.record_followup_notice(
                    title=raw_txt[:240],
                    url=full_url,
                    institution="Yükseköğretim Kurulu (YÖK)",
                )
                continue
            if not any(rel in low for rel in _YOK_RELEVANT_TERMS):
                continue

            seen.add(full_url)
            pub_date = None
            m = _TRAILING_DATE_RE.search(raw_txt)
            if m:
                pub_date = parse_turkish_date(m.group(1))
                raw_txt = raw_txt[: m.start()].strip()

            entries.append(
                {
                    "url": full_url,
                    "title": raw_txt[:240],
                    "published_date": pub_date,
                    "published_iso": pub_date.isoformat() if pub_date else "",
                }
            )
        return entries
