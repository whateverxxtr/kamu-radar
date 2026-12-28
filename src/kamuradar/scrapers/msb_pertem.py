"""Scraper for Millî Savunma Bakanlığı Personel Temin Sistemi (personeltemin.msb.gov.tr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from urllib.parse import parse_qs, urljoin, urlparse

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


_ONCLICK_URL_RE = re.compile(r"location\.href\s*=\s*['\"]([^'\"]+)['\"]", re.IGNORECASE)

_FOLLOWUP_TERMS = (
    "kesin kayıt",
    "sonuç",
    "mülakat",
    "sözlü sınav",
    "çağrı",
    "eğitim duyurusu",
    "ek yerleştirme",
    "yedek",
    "ek süre",
    "düzeltme",
    "iptal",
    "sağlık raporu",
)

_RECRUITMENT_TERMS = (
    "temini",
    "alım",
    "alımı",
    "subay",
    "astsubay",
    "uzman erbaş",
    "sözleşmeli er",
    "memur",
    "sürekli işçi",
    "işçi",
    "sözleşmeli personel",
    "bilişim personeli",
    "sınav ilanı",
)


class MsbPertemScraper(BaseScraper):
    source_id = "msb_pertem"
    display_name = "MSB Personel Temin / PERTEM (personeltemin.msb.gov.tr)"
    homepage_url = "https://personeltemin.msb.gov.tr/"
    description = "Millî Savunma Bakanlığı memur, sözleşmeli personel, işçi, subay, astsubay ve uzman erbaş temin ilanları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("MSB Personel Temin (PERTEM) ilanları taranıyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            resp.raise_for_status()
            entries = self._parse_homepage(resp.text)

        limit = max(1, min(20, settings.max_jobs_per_source))
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"MSB PERTEM'den {len(entries)} temin ilanı ve kılavuz PDF okunuyor...")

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

    def _parse_homepage(self, html_text: str) -> list[dict[str, str]]:
        soup = BeautifulSoup(html_text, "lxml")
        entries: list[dict[str, str]] = []
        seen: set[str] = set()

        # 1. Left column: GÜNCEL TEMİNLER (active recruitments)
        left_col = soup.find("div", class_="tab-border-left")
        right_col = soup.find("div", class_="tab-border-right")

        def _extract_cards(container, *, is_followup_panel: bool) -> None:
            if not container:
                return
            for card in container.find_all("div", class_="item"):
                onclick = card.get("onclick") or ""
                m_url = _ONCLICK_URL_RE.search(onclick)
                if not m_url:
                    a_tag = card.find("a", href=True)
                    rel_url = a_tag["href"].strip() if a_tag else ""
                else:
                    rel_url = m_url.group(1).strip()
                if not rel_url:
                    continue
                full_url = urljoin(self.homepage_url, rel_url)
                if full_url in seen:
                    continue
                seen.add(full_url)

                h3 = card.find("h3")
                # Remove blinking countdown placeholder inside h3
                title_raw = h3.get_text(" ", strip=True) if h3 else card.get_text(" ", strip=True)
                title = clean_whitespace(title_raw)
                if len(title) < 12:
                    continue

                date_el = card.find("p", class_="date")
                pub_raw = clean_whitespace(date_el.get_text(" ", strip=True)) if date_el else ""
                low = tr_lower(title)

                has_followup = any(k in low for k in _FOLLOWUP_TERMS)
                if is_followup_panel or has_followup:
                    self.record_followup_notice(
                        title=title[:240],
                        url=full_url,
                        institution="Millî Savunma Bakanlığı",
                    )
                    if is_followup_panel and (
                        has_followup
                        or not any(w in low for w in ("alım ilanı", "alımı ilanı", "başvuru kılavuzu", "temini ilanı"))
                    ):
                        continue

                if not is_followup_panel or any(w in low for w in _RECRUITMENT_TERMS):
                    qs = parse_qs(urlparse(full_url).query)
                    uid = (qs.get("id") or [""])[0] or full_url.rsplit("/", 1)[-1]
                    entries.append(
                        {
                            "external_id": f"msb-{uid[:80]}",
                            "url": full_url,
                            "title": title[:240],
                            "published_raw": pub_raw,
                        }
                    )

        _extract_cards(left_col, is_followup_panel=False)
        _extract_cards(right_col, is_followup_panel=True)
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
                det = client.get(entry["url"])
                if det.status_code == 200:
                    soup = BeautifulSoup(det.text, "lxml")
                    for a in soup.find_all("a", href=True):
                        href = (a.get("href") or "").strip()
                        low_h = href.lower()
                        if ".pdf" in low_h or "dosyaindir" in low_h:
                            full_pdf = urljoin(entry["url"], href)
                            if full_pdf not in pdf_urls:
                                pdf_urls.append(full_pdf)

                    for noise in soup(["script", "style", "nav", "header", "footer"]):
                        noise.decompose()
                    body_txt = clean_whitespace(soup.body.get_text("\n") if soup.body else "")
                    if len(body_txt) > 50:
                        raw_text = body_txt

                    # Download first attached official guide PDF (DosyaIndir serves %PDF bytes!)
                    for pdf_url in pdf_urls[:1]:
                        try:
                            p_resp = client.get(pdf_url, timeout=35.0)
                            if p_resp.status_code == 200 and p_resp.content.startswith(b"%PDF"):
                                pdf_txt = extract_text_from_pdf_bytes(
                                    p_resp.content, max_pages=20, enable_ocr=enable_ocr
                                )
                                if pdf_txt:
                                    raw_text = clean_whitespace(raw_text + "\n\n" + pdf_txt)
                        except Exception:
                            continue
        except Exception:
            pass

        start_date, deadline = extract_date_range_hints(raw_text)
        deadline_iso = normalize_deadline_iso(deadline)
        if hide_expired and not is_deadline_active(deadline_iso):
            return None

        pub_iso = normalize_deadline_iso(entry.get("published_raw") or "")
        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution="T.C. Millî Savunma Bakanlığı (PERTEM)",
            url=entry["url"],
            category=classify_job_category(entry["title"], body=raw_text),
            city="Tüm Türkiye",
            published_at=pub_iso or entry.get("published_raw", ""),
            application_start=start_date,
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=raw_text[:450],
            raw_text=raw_text[:45000],
            pdf_urls=pdf_urls[:6],
        )
