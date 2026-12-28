"""Scraper for T.C. Sağlık Bakanlığı Yönetim Hizmetleri Genel Müdürlüğü (yhgm.saglik.gov.tr)."""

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
    "sürekli işçi",
    "personel istihdam",
    "personel alım",
    "giriş sınavı",
    "müfettiş yardımc",
    "sözleşmeli",
    "ilk defa ve yeniden atama",
    "devlet hizmeti yükümlülüğü kurası",
    "atama kurası",
    "yerleştirme işlemi",
    "personel görevlendirme",
    "uzman yardımc",
    "işçi alım",
)

_FOLLOWUP_TERMS = (
    "sonuçları",
    "sonucu",
    "sözlü sınav",
    "mülakat",
    "tebligat",
    "ek yerleştirme",
    "atama işlemleri",
    "ek süre",
    "düzeltme",
    "iptal",
    "hakkında açıklama",
    "kura sonucu",
)

_TR_ID_RE = re.compile(r"/TR-(\d+)/", re.IGNORECASE)


class SaglikYhgmScraper(BaseScraper):
    source_id = "saglik_yhgm"
    display_name = "Sağlık Bakanlığı YHGM (yhgm.saglik.gov.tr)"
    homepage_url = "https://yhgm.saglik.gov.tr/TR-10084/duyurular.html"
    description = "Sağlık Bakanlığı sürekli işçi, sözleşmeli sağlık personeli, hekim/eczacı kura ve müfettiş ilanları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("Sağlık Bakanlığı YHGM duyuruları taranıyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.homepage_url)
            resp.raise_for_status()
            entries = self._parse_listing(resp.text)

        limit = max(1, min(20, settings.max_jobs_per_source))
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"Sağlık Bakanlığı YHGM'den {len(entries)} ilan ve PDF okunuyor...")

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

        # YHGM duyurular.html renders clean <tr data-id="129336"><th><a href="/TR-..."> rows
        rows = soup.find_all("tr", attrs={"data-id": True})
        if rows:
            anchors = [a for row in rows for a in row.find_all("a", href=True)]
        else:
            for noise in soup(["nav", "header", "footer"]):
                noise.decompose()
            anchors = soup.find_all("a", href=True)

        for a in anchors:
            href = (a.get("href") or "").strip()
            if not href or not _TR_ID_RE.search(href):
                continue
            full_url = urljoin("https://yhgm.saglik.gov.tr/", href)
            if full_url in seen:
                continue

            title = clean_whitespace(a.get("title") or a.get_text(" ", strip=True))
            if len(title) < 15:
                continue
            seen.add(full_url)
            low = tr_lower(title)

            if any(k in low for k in _FOLLOWUP_TERMS):
                self.record_followup_notice(
                    title=title,
                    url=full_url,
                    institution="T.C. Sağlık Bakanlığı",
                )
                if not any(w in low for w in ("alım ilanı", "alımı ilanı", "giriş sınavı", "personel istihdam")):
                    continue

            if not any(j in low for j in _JOB_TERMS):
                continue

            m_id = _TR_ID_RE.search(full_url)
            ext_id = f"yhgm-{m_id.group(1)}" if m_id else full_url.rsplit("/", 1)[-1][:90]
            entries.append(
                {
                    "external_id": ext_id,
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
                det = client.get(entry["url"])
                if det.status_code == 200:
                    soup = BeautifulSoup(det.text, "lxml")
                    for a in soup.find_all("a", href=True):
                        href = (a.get("href") or "").strip()
                        if ".pdf" in href.lower():
                            full_pdf = urljoin(entry["url"], href)
                            if full_pdf not in pdf_urls:
                                pdf_urls.append(full_pdf)

                    for noise in soup(["script", "style", "nav", "header", "footer", "aside"]):
                        noise.decompose()
                    main = (
                        soup.find(class_=re.compile("page-content|haber|icerik|detail|article", re.I))
                        or soup.find("main")
                        or soup.body
                    )
                    if main:
                        body_txt = clean_whitespace(main.get_text("\n"))
                        if len(body_txt) > 60:
                            raw_text = body_txt

                    # Extract up to 2 attached official PDFs (ilan metni + kadro dağılımı)
                    pdf_chunks: list[str] = []
                    for pdf_url in pdf_urls[:2]:
                        try:
                            p_resp = client.get(pdf_url, timeout=30.0)
                            if p_resp.status_code == 200 and p_resp.content.startswith(b"%PDF"):
                                pdf_txt = extract_text_from_pdf_bytes(
                                    p_resp.content, max_pages=25, enable_ocr=enable_ocr
                                )
                                if pdf_txt:
                                    pdf_chunks.append(pdf_txt)
                        except Exception:
                            continue
                    if pdf_chunks:
                        raw_text = clean_whitespace(raw_text + "\n\n" + "\n\n".join(pdf_chunks))
        except Exception:
            pass

        start_date, deadline = extract_date_range_hints(raw_text)
        deadline_iso = normalize_deadline_iso(deadline)
        if hide_expired and not is_deadline_active(deadline_iso):
            return None

        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution="T.C. Sağlık Bakanlığı (YHGM)",
            url=entry["url"],
            category=classify_job_category(entry["title"], body=raw_text),
            city="Tüm Türkiye",
            application_start=start_date,
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=raw_text[:450],
            raw_text=raw_text[:45000],
            pdf_urls=pdf_urls[:6],
        )
