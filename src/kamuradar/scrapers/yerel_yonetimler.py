"""Scraper for ÇŞİDB Yerel Yönetimler Genel Müdürlüğü (yerelyonetimler.csb.gov.tr) — Belediye ilanları."""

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


_JOB_KEYWORDS = (
    "memur",
    "zabıta",
    "itfaiye",
    "personel",
    "alım ilanı",
    "alımı ilanı",
    "sözleşmeli",
    "mühendis",
    "işçi",
    "kadro",
    "ilk defa atanmak",
)

_FOLLOWUP_KEYWORDS = (
    "düzeltme",
    "ek süre",
    "süre uzat",
    "iptal",
    "sonuç",
    "mülakat",
    "sözlü sınav",
    "başvuruların değerlendirilmesi",
    "kabul edilen",
)

_DUYURU_ID_RE = re.compile(r"-duyuru-(\d+)", re.IGNORECASE)
_CITY_PREFIX_RE = re.compile(r"^([A-ZÇĞİÖŞÜ][A-ZÇĞİÖŞÜa-zçğıöşü]+)\s+İLİ\b")


class YerelYonetimlerScraper(BaseScraper):
    source_id = "yerel_yonetimler"
    display_name = "Yerel Yönetimler / Belediyeler (csb.gov.tr)"
    homepage_url = "https://yerelyonetimler.csb.gov.tr/duyurular"
    description = "Belediye memur, zabıta, itfaiye eri, mühendis ve sözleşmeli personel ilanları (Türkiye IP'si gerekir)"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("Yerel Yönetimler (Belediye) ilanları taranıyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            if resp.status_code == 403:
                raise RuntimeError(
                    "yerelyonetimler.csb.gov.tr 403 döndürdü (Türkiye IP'si gerektirir)."
                )
            resp.raise_for_status()
            entries = self._parse_listing(resp.text)

        limit = max(1, min(25, settings.max_jobs_per_source))
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"Yerel Yönetimler'den {len(entries)} belediye ilanı okunuyor...")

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
            if not href or href.startswith(("#", "javascript:")):
                continue
            low_href = href.lower()
            if "-duyuru-" not in low_href and "/duyuru" not in low_href:
                continue

            title = clean_whitespace(a.get_text(" ", strip=True))
            if len(title) < 15:
                continue
            low_title = tr_lower(title)
            full_url = urljoin("https://yerelyonetimler.csb.gov.tr/", href)
            if full_url in seen:
                continue
            seen.add(full_url)

            institution, city = self._extract_municipality_and_city(title)

            if any(k in low_title for k in _FOLLOWUP_KEYWORDS):
                self.record_followup_notice(
                    title=title,
                    url=full_url,
                    institution=institution or "Belediye Başkanlığı",
                )
                # Still keep "düzeltme" / "ek süre" only as follow-up unless it's a main recruitment call
                if not any(w in low_title for w in ("alım ilanı", "alımı ilanı", "ilk defa atanmak")):
                    continue

            if not any(k in low_title for k in _JOB_KEYWORDS):
                continue

            m_id = _DUYURU_ID_RE.search(full_url)
            ext_id = f"yy-{m_id.group(1)}" if m_id else full_url.rstrip("/").rsplit("/", 1)[-1][:100]
            entries.append(
                {
                    "external_id": ext_id,
                    "url": full_url,
                    "title": title[:240],
                    "institution": institution[:180],
                    "city": city,
                }
            )
        return entries

    @staticmethod
    def _extract_municipality_and_city(title: str) -> tuple[str, str]:
        city = ""
        m_city = _CITY_PREFIX_RE.search(title)
        if m_city:
            raw_city = m_city.group(1)
            city = raw_city[0].upper() + tr_lower(raw_city[1:])

        m_inst = re.search(
            r"([A-ZÇĞİÖŞÜ0-9\s.'-]{3,90}?BELEDİYE(?:Sİ| BAŞKANLIĞI| BAŞKANLIĞINA))",
            title,
            flags=re.I,
        )
        if m_inst:
            inst = clean_whitespace(m_inst.group(1))
            inst = re.sub(r"BAŞKANLIĞINA$", "BAŞKANLIĞI", inst, flags=re.I)
            return inst, city
        return "Yerel Yönetim / Belediye", city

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
            with build_http_client(timeout=30.0) as client:
                r = client.get(entry["url"], headers={"Referer": self.homepage_url})
                if r.status_code == 200:
                    if r.content.startswith(b"%PDF"):
                        raw_text = extract_text_from_pdf_bytes(r.content, max_pages=25, enable_ocr=enable_ocr)
                        pdf_urls = [entry["url"]]
                    else:
                        soup = BeautifulSoup(r.text, "lxml")
                        for tag in soup.find_all(["a", "iframe", "embed"]):
                            h = tag.get("href") or tag.get("src") or ""
                            if ".pdf" in h.lower() or "webdosya.csb.gov.tr" in h.lower():
                                u = urljoin(entry["url"], h.strip())
                                if u not in pdf_urls:
                                    pdf_urls.append(u)
                        for noise in soup(["script", "style", "nav", "header", "footer"]):
                            noise.decompose()
                        main = (
                            soup.find("article")
                            or soup.find("main")
                            or soup.find("div", class_=re.compile("content|detail|duyuru|haber", re.I))
                            or soup.body
                        )
                        page_txt = clean_whitespace(main.get_text("\n")) if main else ""
                        pdf_chunks: list[str] = []
                        for pu in pdf_urls[:3]:
                            try:
                                pr = client.get(pu, timeout=25.0)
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

        category = classify_job_category(entry["title"], "Belediye Memur", raw_text)
        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution=entry["institution"],
            url=entry["url"],
            category=category,
            city=entry["city"],
            application_start=start_date,
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=raw_text[:350],
            raw_text=raw_text,
            pdf_urls=pdf_urls[:4],
        )
