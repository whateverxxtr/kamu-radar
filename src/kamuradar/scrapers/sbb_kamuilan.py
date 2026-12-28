"""Scraper for Cumhurbaşkanlığı Strateji ve Bütçe Başkanlığı Kamu İlan Portalı (kamuilan.sbb.gov.tr)."""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    extract_deadline_hint,
    extract_text_from_pdf_bytes,
    is_deadline_active,
    normalize_deadline_iso,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


class SbbKamuIlanScraper(BaseScraper):
    source_id = "sbb_kamuilan"
    display_name = "SBB Kamu İlan Portalı (kamuilan.sbb.gov.tr)"
    homepage_url = "https://kamuilan.sbb.gov.tr/"
    description = "Memur, sözleşmeli, akademik ve işçi alımlarının toplandığı resmi SBB portalı (Türkiye IP'si gerekir)"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        if progress:
            progress("SBB Kamu İlan Portalı taranıyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            if resp.status_code == 403 or "Access Restricted" in resp.text[:500]:
                raise RuntimeError(
                    "kamuilan.sbb.gov.tr 403/Erişim Kısıtı döndürdü "
                    "(Türkiye IP'si gerektirir; VPN kapalıyken tekrar deneyin)."
                )
            resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "lxml")
            links = self._extract_listing_links(soup)
            links = links[: max(1, settings.max_jobs_per_source)]

            postings: list[JobPosting] = []
            for idx, entry in enumerate(links, start=1):
                if progress and (idx == 1 or idx % 5 == 0):
                    progress(f"SBB ilan detayları okunuyor ({idx}/{len(links)})...")

                detail_url = entry["url"]
                raw_text = entry["title"]
                pdf_urls: list[str] = []

                try:
                    det_resp = client.get(detail_url)
                    if det_resp.status_code == 200:
                        parsed = self._parse_detail_page(
                            client, det_resp.text, detail_url, enable_ocr=settings.enable_pdf_ocr
                        )
                        if parsed["text"]:
                            raw_text = parsed["text"]
                        pdf_urls = parsed["pdf_urls"]
                except Exception:
                    pass

                deadline = entry["deadline"] or extract_deadline_hint(raw_text)
                deadline_iso = normalize_deadline_iso(deadline)
                if settings.hide_expired and not is_deadline_active(deadline_iso):
                    continue
                category = classify_job_category(entry["title"], entry["category_hint"], raw_text)

                postings.append(
                    JobPosting(
                        source=self.source_id,
                        external_id=entry["external_id"],
                        title=entry["title"],
                        institution=entry["institution"],
                        url=detail_url,
                        category=category,
                        city="",
                        published_at="",
                        deadline=deadline,
                        deadline_iso=deadline_iso,
                        summary=raw_text[:350],
                        raw_text=raw_text,
                        pdf_urls=pdf_urls,
                        metadata={"sbb_date_range": entry["date_range"]},
                    )
                )

            return postings

    def _extract_listing_links(self, soup: BeautifulSoup) -> list[dict[str, str]]:
        entries: list[dict[str, str]] = []
        seen: set[str] = set()

        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "ilandetay" not in href.lower():
                continue
            full_url = urljoin(self.homepage_url, href)
            if full_url in seen:
                continue
            seen.add(full_url)

            text = clean_whitespace(a.get_text(" ", strip=True))
            if not text or len(text) < 6:
                continue

            # Extract optional date range like "( 24 Aralık - 7 Ocak)"
            date_range = ""
            m_date = re.search(r"\(([^)]*\d[^)]*)\)\s*$", text)
            if m_date:
                date_range = m_date.group(1).strip()
                text = text[: m_date.start()].strip()

            # Split institution & title if structured across child elements or newlines
            children = [clean_whitespace(c.get_text(" ", strip=True)) for c in a.find_all(["h5", "h6", "strong", "b", "span", "p", "div"], recursive=False)]
            children = [c for c in children if c]
            if len(children) >= 2:
                institution = children[0]
                title = " - ".join(children[1:])
            else:
                institution, title = self._guess_institution(text)

            qs = parse_qs(urlparse(full_url).query)
            ext_id = ""
            for key in ("id", "ilanId", "m", "i"):
                if key in qs and qs[key]:
                    ext_id = qs[key][0]
                    break
            if not ext_id:
                ext_id = full_url.rsplit("/", 1)[-1]

            deadline = ""
            if "-" in date_range:
                deadline = date_range.split("-")[-1].strip()

            entries.append(
                {
                    "external_id": ext_id,
                    "url": full_url,
                    "institution": institution[:180],
                    "title": (title or text)[:240],
                    "date_range": date_range,
                    "deadline": deadline,
                    "category_hint": "",
                }
            )
        return entries

    @staticmethod
    def _guess_institution(text: str) -> tuple[str, str]:
        m = re.match(
            r"^(.+?(?:BAKANLIĞI|ÜNİVERSİTESİ|BAŞKANLIĞI|GENEL MÜDÜRLÜĞÜ|BELEDİYE BAŞKANLIĞI|KURUMU|AJANSI))\.?\s+(.+)$",
            text,
            flags=re.I,
        )
        if m:
            return m.group(1).strip(), m.group(2).strip()
        return "", text

    def _parse_detail_page(
        self, client, html_text: str, base_url: str, *, enable_ocr: bool = True
    ) -> dict:
        soup = BeautifulSoup(html_text, "lxml")
        pdf_urls: list[str] = []
        for tag in soup.find_all(["a", "iframe", "embed", "object"]):
            href = tag.get("href") or tag.get("src") or tag.get("data") or ""
            if ".pdf" in href.lower():
                pdf_url = urljoin(base_url, href.strip())
                if pdf_url not in pdf_urls:
                    pdf_urls.append(pdf_url)

        for noise in soup(["script", "style", "nav", "header", "footer"]):
            noise.decompose()

        main_node = soup.find("main") or soup.find("article") or soup.find("div", id=re.compile("content|ilan|detay", re.I)) or soup.body
        page_text = clean_whitespace(main_node.get_text("\n", strip=True)) if main_node else ""

        pdf_texts: list[str] = []
        for pdf_url in pdf_urls[:3]:
            try:
                r = client.get(pdf_url)
                if r.status_code == 200 and r.content.startswith(b"%PDF"):
                    extracted = extract_text_from_pdf_bytes(r.content, enable_ocr=enable_ocr)
                    if extracted:
                        pdf_texts.append(extracted)
            except Exception:
                continue

        combined = "\n\n".join(p for p in [page_text, *pdf_texts] if p)
        return {"text": clean_whitespace(combined), "pdf_urls": pdf_urls}
