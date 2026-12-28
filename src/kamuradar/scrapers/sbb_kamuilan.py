"""Scraper for Cumhurbaşkanlığı Strateji ve Bütçe Başkanlığı Kamu İlan Portalı (kamuilan.sbb.gov.tr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
import hashlib
import re
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    extract_deadline_hint,
    extract_text_from_image_bytes,
    extract_text_from_pdf_bytes,
    is_deadline_active,
    normalize_deadline_iso,
    parse_turkish_date,
    tr_fold,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_DATE_RANGE_RE = re.compile(
    r"(\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+(?:\s+\d{4})?)\s*[-–]\s*(\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+(?:\s+\d{4})?)"
)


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
        self.reset_followup_notices()
        if progress:
            progress("SBB Kamu İlan Portalı taranıyor...")

        with build_http_client(timeout=25.0) as client:
            resp = client.get(self.homepage_url)
            if resp.status_code == 403 or "Access Restricted" in resp.text[:500]:
                raise RuntimeError(
                    "kamuilan.sbb.gov.tr 403/Erişim Kısıtı döndürdü "
                    "(Türkiye IP'si gerektirir; VPN kapalıyken tekrar deneyin)."
                )
            resp.raise_for_status()

            soup = BeautifulSoup(resp.text, "lxml")
            entries = self._extract_listing_links(soup)

        # Filter expired entries BEFORE downloading PDFs to save time & bandwidth
        if settings.hide_expired:
            entries = [e for e in entries if is_deadline_active(e["deadline_iso"])]

        limit = max(1, settings.max_jobs_per_source)
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"SBB'den {len(entries)} aktif ilanın PDF/detay metni okunuyor...")

        ordered: list[tuple[int, JobPosting]] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(
                    self._fetch_and_build_posting,
                    entry,
                    enable_ocr=settings.enable_pdf_ocr,
                    hide_expired=settings.hide_expired,
                ): idx
                for idx, entry in enumerate(entries)
            }
            done_count = 0
            for fut in as_completed(futs):
                idx = futs[fut]
                done_count += 1
                if progress and (done_count == 1 or done_count % 5 == 0 or done_count == len(entries)):
                    progress(f"SBB ilan PDF'leri okunuyor ({done_count}/{len(entries)})...")
                try:
                    posting = fut.result()
                    if posting is not None:
                        ordered.append((idx, posting))
                except Exception:
                    continue

        ordered.sort(key=lambda x: x[0])
        return [p for _, p in ordered]

    def _fetch_and_build_posting(
        self,
        entry: dict[str, str],
        *,
        enable_ocr: bool = True,
        hide_expired: bool = True,
    ) -> JobPosting | None:
        detail_url = entry["url"]
        raw_text = entry["title"]
        pdf_urls: list[str] = []

        try:
            with build_http_client(timeout=45.0) as client:
                det_resp = client.get(
                    detail_url,
                    headers={"Referer": self.homepage_url},
                )
                if det_resp.status_code == 200:
                    parsed = self._parse_detail_response(
                        client,
                        det_resp.content,
                        det_resp.headers.get("content-type", ""),
                        det_resp.text if not det_resp.content.startswith(b"%PDF") else "",
                        detail_url,
                        enable_ocr=enable_ocr,
                    )
                    if parsed["text"]:
                        raw_text = parsed["text"]
                    pdf_urls = parsed["pdf_urls"]
        except Exception:
            pass

        ref_date: date | None = None
        if entry.get("published_at"):
            try:
                ref_date = date.fromisoformat(entry["published_at"][:10])
            except ValueError:
                ref_date = None

        deadline = entry["deadline"] or extract_deadline_hint(raw_text)
        deadline_iso = entry["deadline_iso"] or normalize_deadline_iso(deadline, reference_date=ref_date)
        if hide_expired and not is_deadline_active(deadline_iso):
            return None

        category = classify_job_category(entry["title"], entry["category_hint"], raw_text)

        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution=entry["institution"],
            url=detail_url,
            category=category,
            city="",
            published_at=entry.get("published_at", ""),
            application_start=entry.get("application_start", ""),
            deadline=deadline,
            deadline_iso=deadline_iso,
            summary=raw_text[:350],
            raw_text=raw_text,
            pdf_urls=pdf_urls,
            metadata={"sbb_date_range": entry.get("date_range", "")},
        )

    def _extract_listing_links(self, soup: BeautifulSoup) -> list[dict[str, str]]:
        """Parse official SBB #nav2 > li structure first, with generic ilanDetay link fallback."""
        entries: list[dict[str, str]] = []
        seen_ids: set[str] = set()

        # 1. Official SBB homepage DOM: #nav2 > li -> time(h4, h3) + a.xx(.alt_p1, .alt_p2 + em)
        nav_items = soup.select("#nav2 > li")
        if nav_items:
            for li in nav_items:
                t = li.select_one("time")
                pub_date: date | None = None
                if t:
                    day_el = t.find("h4")
                    mon_el = t.find("h3")
                    day_txt = day_el.get_text(strip=True) if day_el else ""
                    mon_txt = mon_el.get_text(strip=True) if mon_el else ""
                    if day_txt and mon_txt:
                        pub_date = parse_turkish_date(f"{day_txt} {mon_txt}")
                pub_iso = pub_date.isoformat() if pub_date else ""

                for a in li.select("a.xx") or li.find_all("a", href=True):
                    href = (a.get("href") or "").strip()
                    if not href or "ilandetay" not in href.lower():
                        continue
                    full_url = urljoin(self.homepage_url, href)

                    inst_el = a.select_one(".alt_p1")
                    p2_el = a.select_one(".alt_p2")
                    if inst_el and p2_el:
                        institution = clean_whitespace(inst_el.get_text(" ", strip=True))
                        # Extract date range from <em> without mutating soup permanently
                        em_el = p2_el.find("em")
                        date_range = clean_whitespace(em_el.get_text(" ", strip=True)) if em_el else ""
                        p2_copy = BeautifulSoup(str(p2_el), "lxml")
                        for em in p2_copy.find_all("em"):
                            em.decompose()
                        title = clean_whitespace(p2_copy.get_text(" ", strip=True))
                    else:
                        raw_text = clean_whitespace(a.get_text(" ", strip=True))
                        title, date_range = self._split_trailing_date_range(raw_text)
                        institution, title = self._guess_institution(title)

                    if not title:
                        continue
                    if self._is_cancelled(title) or "duzeltme" in tr_fold(title) or "ek sure" in tr_fold(title):
                        self.record_followup_notice(
                            title=title,
                            url=full_url,
                            institution=institution,
                        )
                        if self._is_cancelled(title):
                            continue

                    app_start, deadline, deadline_iso = self._parse_range_dates(date_range, ref_date=pub_date)
                    ext_id = self._stable_external_id(institution, title, pub_iso, deadline_iso, full_url)
                    if ext_id in seen_ids:
                        continue
                    seen_ids.add(ext_id)

                    entries.append(
                        {
                            "external_id": ext_id,
                            "url": full_url,
                            "institution": institution[:180],
                            "title": title[:240],
                            "published_at": pub_iso,
                            "application_start": app_start,
                            "date_range": date_range,
                            "deadline": deadline,
                            "deadline_iso": deadline_iso,
                            "category_hint": "",
                        }
                    )
            if entries:
                return entries

        # 2. Fallback parser for generic ilanDetay links (e.g. archive or simplified HTML)
        for a in soup.find_all("a", href=True):
            href = (a.get("href") or "").strip()
            if "ilandetay" not in href.lower():
                continue
            full_url = urljoin(self.homepage_url, href)

            text = clean_whitespace(a.get_text(" ", strip=True))
            if not text or len(text) < 6:
                continue

            cleaned_text, date_range = self._split_trailing_date_range(text)

            children = [
                clean_whitespace(c.get_text(" ", strip=True))
                for c in a.find_all(["h5", "h6", "strong", "b", "span", "p", "div"], recursive=False)
            ]
            children = [c for c in children if c]
            if len(children) >= 2:
                institution = children[0]
                title, child_range = self._split_trailing_date_range(" - ".join(children[1:]))
                if child_range and not date_range:
                    date_range = child_range
            else:
                institution, title = self._guess_institution(cleaned_text)

            if not title or self._is_cancelled(title):
                continue

            app_start, deadline, deadline_iso = self._parse_range_dates(date_range, ref_date=None)

            # Prefer explicit numeric id if present (e.g. ilanDetay.aspx?id=4455), else stable hash
            qs = parse_qs(urlparse(full_url).query)
            ext_id = ""
            for key in ("id", "ilanId", "m", "i"):
                if key in qs and qs[key]:
                    ext_id = qs[key][0]
                    break
            if not ext_id:
                ext_id = self._stable_external_id(institution, title, "", deadline_iso, full_url)

            if ext_id in seen_ids:
                continue
            seen_ids.add(ext_id)

            entries.append(
                {
                    "external_id": ext_id,
                    "url": full_url,
                    "institution": institution[:180],
                    "title": (title or cleaned_text)[:240],
                    "published_at": "",
                    "application_start": app_start,
                    "date_range": date_range,
                    "deadline": deadline,
                    "deadline_iso": deadline_iso,
                    "category_hint": "",
                }
            )
        return entries

    @staticmethod
    def _is_cancelled(title: str) -> bool:
        folded = tr_fold(title)
        return "iptal ilani" in folded or "iptal edildi" in folded or "iptal edilmistir" in folded

    @staticmethod
    def _split_trailing_date_range(text: str) -> tuple[str, str]:
        """Extract either parenthesized '(24 Aralık - 7 Ocak)' or bare trailing '28 Aralık - 11 Ocak'."""
        m_paren = re.search(r"\(([^)]*\d[^)]*)\)\s*$", text)
        if m_paren:
            return text[: m_paren.start()].strip(), m_paren.group(1).strip()

        m_bare = re.search(
            r"(\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+(?:\s+\d{4})?\s*[-–]\s*\d{1,2}\s+[A-Za-zÇĞİÖŞÜçğıöşü]+(?:\s+\d{4})?)\s*$",
            text,
        )
        if m_bare:
            return text[: m_bare.start()].strip(), m_bare.group(1).strip()
        return text, ""

    @staticmethod
    def _parse_range_dates(
        date_range: str, *, ref_date: date | None = None
    ) -> tuple[str, str, str]:
        """Parse '28 Aralık - 11 Ocak' into (application_start, deadline_raw, deadline_iso)."""
        if not date_range:
            return "", "", ""
        m = _DATE_RANGE_RE.search(date_range)
        if m:
            start_raw = m.group(1).strip()
            end_raw = m.group(2).strip()
            start_dt = parse_turkish_date(start_raw, reference_date=ref_date)
            end_dt = parse_turkish_date(end_raw, reference_date=start_dt or ref_date)
            return (
                start_dt.isoformat() if start_dt else start_raw,
                end_raw,
                end_dt.isoformat() if end_dt else "",
            )
        end_raw = date_range.split("-")[-1].strip() if "-" in date_range else date_range.strip()
        end_iso = normalize_deadline_iso(end_raw, reference_date=ref_date)
        return "", end_raw, end_iso

    @staticmethod
    def _stable_external_id(
        institution: str,
        title: str,
        published_at: str,
        deadline_iso: str,
        full_url: str,
    ) -> str:
        """Build a stable dedup ID immune to SBB's rotating encrypted `kod=` URL query tokens."""
        key = f"{tr_fold(institution)}|{tr_fold(title)}|{published_at or deadline_iso}"
        if not institution and not title:
            key = full_url
        return "sbb-" + hashlib.sha1(key.encode("utf-8", errors="ignore")).hexdigest()[:16]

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

    def _parse_detail_response(
        self,
        client,
        raw_bytes: bytes,
        content_type: str,
        html_text: str,
        base_url: str,
        *,
        enable_ocr: bool = True,
    ) -> dict:
        """Handle direct raw PDF responses, direct image responses, and HTML detail wrappers."""
        ct_l = (content_type or "").lower()
        is_pdf = raw_bytes.startswith(b"%PDF") or "application/pdf" in ct_l
        if is_pdf:
            extracted = extract_text_from_pdf_bytes(raw_bytes, max_pages=30, enable_ocr=enable_ocr)
            return {"text": clean_whitespace(extracted), "pdf_urls": [base_url]}
        is_image = (
            ct_l.startswith("image/")
            or raw_bytes.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n"))
            or (raw_bytes.startswith(b"RIFF") and b"WEBP" in raw_bytes[:16])
        )
        if is_image and enable_ocr:
            extracted = extract_text_from_image_bytes(raw_bytes)
            return {"text": clean_whitespace(extracted), "pdf_urls": [base_url]}
        return self._parse_detail_page(client, html_text, base_url, enable_ocr=enable_ocr)

    def _parse_detail_page(
        self, client, html_text: str, base_url: str, *, enable_ocr: bool = True
    ) -> dict:
        soup = BeautifulSoup(html_text, "lxml")
        pdf_urls: list[str] = []
        img_urls: list[str] = []
        for tag in soup.find_all(["a", "iframe", "embed", "object"]):
            href = tag.get("href") or tag.get("src") or tag.get("data") or ""
            low = href.lower()
            if ".pdf" in low or "dosya" in low or "ilandetay" in low:
                pdf_url = urljoin(base_url, href.strip())
                if pdf_url != base_url and pdf_url not in pdf_urls:
                    pdf_urls.append(pdf_url)
            elif any(low.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")):
                img_url = urljoin(base_url, href.strip())
                if img_url not in img_urls:
                    img_urls.append(img_url)

        for img_tag in soup.find_all("img", src=True):
            src = (img_tag.get("src") or "").strip()
            low_s = src.lower()
            if not src or src.startswith("data:") or any(
                skip in low_s for skip in ("logo", "icon", "favicon", "banner", "flag", "sprite", "svg")
            ):
                continue
            full_img = urljoin(base_url, src)
            if full_img not in img_urls:
                img_urls.append(full_img)

        for noise in soup(["script", "style", "nav", "header", "footer"]):
            noise.decompose()

        main_node = (
            soup.find("main")
            or soup.find("article")
            or soup.find("div", id=re.compile("content|ilan|detay", re.I))
            or soup.body
        )
        page_text = clean_whitespace(main_node.get_text("\n", strip=True)) if main_node else ""

        pdf_texts: list[str] = []
        verified_pdfs: list[str] = []
        for pdf_url in pdf_urls[:3]:
            try:
                r = client.get(pdf_url, headers={"Referer": base_url})
                ct = (r.headers.get("content-type") or "").lower()
                if r.status_code == 200 and (r.content.startswith(b"%PDF") or "application/pdf" in ct):
                    verified_pdfs.append(pdf_url)
                    extracted = extract_text_from_pdf_bytes(
                        r.content, max_pages=30, enable_ocr=enable_ocr
                    )
                    if extracted:
                        pdf_texts.append(extracted)
                elif r.status_code == 200 and enable_ocr and ct.startswith("image/"):
                    extracted = extract_text_from_image_bytes(r.content)
                    if extracted:
                        pdf_texts.append(extracted)
            except Exception:
                continue

        combined = "\n\n".join(p for p in [page_text, *pdf_texts] if p)

        # If HTML + PDF still yielded very little text, OCR content images embedded on the page
        if len(combined) < 350 and enable_ocr and img_urls:
            img_texts: list[str] = []
            for img_url in img_urls[:3]:
                try:
                    ir = client.get(img_url, headers={"Referer": base_url}, timeout=15.0)
                    if ir.status_code == 200 and len(ir.content) >= 8192:
                        txt = extract_text_from_image_bytes(ir.content)
                        if txt:
                            img_texts.append(txt)
                except Exception:
                    continue
            if img_texts:
                combined = "\n\n".join(p for p in [combined, *img_texts] if p)

        return {"text": clean_whitespace(combined), "pdf_urls": verified_pdfs}
