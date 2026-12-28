"""Scraper for ÖSYM KPSS Merkezi Atama / Tercih Kılavuzu / Başvuru Duyuruları (osym.gov.tr)."""

from __future__ import annotations

from datetime import date, timedelta
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    clean_whitespace,
    extract_date_range_hints,
    is_deadline_active,
    normalize_deadline_iso,
    parse_turkish_date,
    tr_lower,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_ACTIONABLE_TERMS = (
    "tercih",
    "yerleştirme yapmak için",
    "kılavuz",
    "başvuruların alınması",
    "başvuru",
    "kadro ve pozisyon",
    "ekpss",
)

_SKIP_TERMS = (
    "sonuçları açıklandı",
    "sayısal bilgiler",
    "soru kitapçığı",
    "cevap anahtarı",
    "cevap kâğıtları",
    "branş bazında sıralama",
    "sınava giriş belgeleri",
    "nüfus müdürlükleri",
)

_LEADING_DATE_RE = re.compile(
    r"^(\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+\s+\d{4})\s+(.+)$"
)


class OsymScraper(BaseScraper):
    source_id = "osym"
    display_name = "ÖSYM KPSS Merkezi Atama & Duyurular"
    homepage_url = "https://www.osym.gov.tr/SinavGrubu/Index/3"
    description = "ÖSYM KPSS merkezi yerleştirme, tercih kılavuzu ve başvuru duyuruları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("ÖSYM KPSS tercih ve başvuru duyuruları kontrol ediliyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            resp.raise_for_status()
            entries = self._parse_announcements(resp.text)

            # Focus on recent (last 90 days) actionable calls
            cutoff = date.today() - timedelta(days=90)
            filtered = [
                e for e in entries
                if not e["published_date"] or e["published_date"] >= cutoff
            ]
            filtered = filtered[: max(1, min(15, settings.max_jobs_per_source))]

            postings: list[JobPosting] = []
            for entry in filtered:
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
                except Exception:
                    pass

                start_date, deadline = extract_date_range_hints(detail_text)
                deadline_iso = normalize_deadline_iso(deadline, reference_date=entry["published_date"])

                if settings.hide_expired and not is_deadline_active(deadline_iso):
                    continue

                ext_id = entry["url"].rstrip("/").rsplit("/", 1)[-1][:120]
                postings.append(
                    JobPosting(
                        source=self.source_id,
                        external_id=ext_id,
                        title=entry["title"],
                        institution="T.C. ÖSYM (Merkezi Yerleştirme)",
                        url=entry["url"],
                        category="memur",
                        city="Tüm Türkiye",
                        published_at=entry["published_iso"],
                        application_start=start_date,
                        deadline=deadline,
                        deadline_iso=deadline_iso,
                        summary=detail_text[:350],
                        raw_text=detail_text,
                        pdf_urls=pdf_urls[:6],
                    )
                )

            return postings

    def _parse_announcements(self, html_text: str) -> list[dict]:
        soup = BeautifulSoup(html_text, "lxml")
        items: list[dict] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if not href or href.startswith(("#", "javascript:")):
                continue
            raw_txt = " ".join(a.get_text(" ", strip=True).split())
            if len(raw_txt) < 20:
                continue

            low = tr_lower(raw_txt)
            if any(skip in low for skip in _SKIP_TERMS):
                if "sonuç" in low:
                    self.record_followup_notice(
                        title=raw_txt[:240],
                        url=urljoin("https://www.osym.gov.tr/", href),
                        institution="T.C. ÖSYM",
                    )
                continue
            if not any(act in low for act in _ACTIONABLE_TERMS):
                continue

            full_url = urljoin("https://www.osym.gov.tr/", href)
            if full_url in seen:
                continue
            seen.add(full_url)

            pub_date = None
            title = raw_txt
            m = _LEADING_DATE_RE.match(raw_txt)
            if m:
                pub_date = parse_turkish_date(m.group(1))
                title = m.group(2).strip()

            items.append(
                {
                    "url": full_url,
                    "title": title[:240],
                    "published_date": pub_date,
                    "published_iso": pub_date.isoformat() if pub_date else "",
                }
            )
        return items
