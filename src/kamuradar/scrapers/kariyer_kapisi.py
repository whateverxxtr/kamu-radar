"""Scraper for Cumhurbaşkanlığı Kariyer Kapısı (kariyerkapisi.gov.tr)."""

from __future__ import annotations

from email.utils import parsedate_to_datetime
import re
from urllib.parse import parse_qs, urlparse
import xml.etree.ElementTree as ET

import httpx

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    extract_deadline_hint,
    is_deadline_active,
    normalize_deadline_iso,
)
from kamuradar.scrapers.base import (
    BaseScraper,
    ProgressCallback,
    build_http_client,
    html_or_bbcode_to_text,
)


class KariyerKapisiScraper(BaseScraper):
    source_id = "kariyer_kapisi"
    display_name = "Kariyer Kapısı (CBİKO)"
    homepage_url = "https://kariyerkapisi.gov.tr/isealim"
    description = "Cumhurbaşkanlığı Kamu İşe Alım resmi RSS akışı ve detaylı alt ilan API'si"

    RSS_URL = "https://kariyerkapisi.gov.tr/RSS"
    API_BASE = "https://api.kariyerkapisi.gov.tr/api"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        if progress:
            progress("Kariyer Kapısı RSS akışı okunuyor...")

        with build_http_client(timeout=20.0) as client:
            resp = client.get(self.RSS_URL)
            resp.raise_for_status()
            rss_items = self._parse_rss(resp.text)

            limit = max(1, settings.max_jobs_per_source)
            rss_items = rss_items[:limit]

            # Try enriching items with full official API detail + sub-positions.
            # If api.kariyerkapisi.gov.tr is unreachable (e.g. non-TR VPN), trip circuit breaker fast.
            api_available = True
            api_fail_streak = 0
            postings: list[JobPosting] = []

            for idx, item in enumerate(rss_items, start=1):
                guid = item["guid"]
                detail_text = item["description"]
                deadline = ""
                cities: set[str] = set()
                institution = item["institution"]
                title = item["title"]
                category_hint = item["category_hint"]
                meta: dict[str, object] = {"rss_category": category_hint}
                enriched = None

                if api_available and guid:
                    if progress and (idx == 1 or idx % 5 == 0):
                        progress(f"Kariyer Kapısı detayları alınıyor ({idx}/{len(rss_items)})...")
                    try:
                        enriched = self._fetch_api_detail(client, guid)
                        api_fail_streak = 0
                        if enriched:
                            if enriched.get("institution"):
                                institution = enriched["institution"]
                            if enriched.get("title"):
                                title = enriched["title"]
                            if enriched.get("deadline"):
                                deadline = enriched["deadline"]
                            if enriched.get("cities"):
                                cities.update(enriched["cities"])
                            if enriched.get("text"):
                                detail_text = enriched["text"]
                            if enriched.get("category_hint"):
                                category_hint = enriched["category_hint"]
                            meta["api_enriched"] = True
                            meta["sub_position_count"] = enriched.get("sub_count", 0)
                    except (httpx.ConnectTimeout, httpx.ConnectError, httpx.ReadTimeout):
                        api_fail_streak += 1
                        if api_fail_streak >= 3:
                            api_available = False
                        meta["api_note"] = "api.kariyerkapisi.gov.tr erişilemedi (RSS özeti kullanıldı)"
                    except Exception:
                        meta["api_enriched"] = False

                if not deadline:
                    deadline = extract_deadline_hint(detail_text)
                deadline_iso = normalize_deadline_iso(deadline)
                if settings.hide_expired and not is_deadline_active(deadline_iso):
                    continue

                category = classify_job_category(title, category_hint, detail_text)
                city_str = ", ".join(sorted(cities)) if cities else ""

                postings.append(
                    JobPosting(
                        source=self.source_id,
                        external_id=guid or item["link"],
                        title=title,
                        institution=institution,
                        url=item["link"],
                        category=category,
                        city=city_str,
                        published_at=item["published_at"],
                        application_start=enriched.get("start_date", "") if api_available and guid and isinstance(locals().get("enriched"), dict) else "",
                        deadline=deadline,
                        deadline_iso=deadline_iso,
                        summary=detail_text[:350],
                        raw_text=detail_text,
                        metadata=meta,
                    )
                )

            return postings

    def _parse_rss(self, xml_text: str) -> list[dict[str, str]]:
        # Strip optional UTF-8 BOM
        cleaned = xml_text.lstrip("\ufeff").strip()
        root = ET.fromstring(cleaned)
        results: list[dict[str, str]] = []

        for item in root.findall(".//item"):
            link = (item.findtext("link") or "").strip()
            raw_title = clean_whitespace(item.findtext("title") or "")
            raw_desc = html_or_bbcode_to_text(item.findtext("description") or "")
            category_hint = (item.findtext("category") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()

            published_at = ""
            if pub_raw:
                try:
                    published_at = parsedate_to_datetime(pub_raw).strftime("%Y-%m-%d")
                except Exception:
                    published_at = pub_raw[:16]

            guid = self._extract_guid(link) or (item.findtext("guid") or "").strip()
            institution, title = self._split_institution_title(raw_title)

            if not title:
                continue

            results.append(
                {
                    "guid": guid,
                    "link": link or self.homepage_url,
                    "title": title,
                    "institution": institution,
                    "description": raw_desc or raw_title,
                    "category_hint": category_hint,
                    "published_at": published_at,
                }
            )
        return results

    @staticmethod
    def _extract_guid(url: str) -> str:
        if not url:
            return ""
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        vals = qs.get("i") or qs.get("I")
        if vals:
            return vals[0].strip()
        return ""

    @staticmethod
    def _split_institution_title(raw_title: str) -> tuple[str, str]:
        if " - " in raw_title:
            parts = raw_title.split(" - ", 1)
            inst = parts[0].strip()
            title = parts[1].strip()
            return inst, title or raw_title
        return "", raw_title

    def _fetch_api_detail(self, client: httpx.Client, guid: str) -> dict | None:
        headers = {
            "Content-Type": "application/json",
            "Origin": "https://kariyerkapisi.gov.tr",
            "Referer": f"https://kariyerkapisi.gov.tr/IlanDetay?i={guid}",
        }
        # Shorter timeout for API enrichment so unreachable API fails quickly
        r_main = client.post(
            f"{self.API_BASE}/ilan/GetIlanPreviewPublic",
            json={"ilanGuid": guid},
            headers=headers,
            timeout=httpx.Timeout(12.0, connect=6.0),
        )
        if r_main.status_code != 200:
            return None
        data = r_main.json()
        if not isinstance(data, dict):
            return None

        institution = clean_whitespace(
            " - ".join(p for p in [data.get("kurumAdi", ""), data.get("birimAdi", "")] if p)
        )
        title = clean_whitespace(data.get("ilanBaslik") or "")
        deadline = self._fmt_iso_date(data.get("bitTarih") or "")
        start_date = self._fmt_iso_date(data.get("basTarih") or "")
        main_body = html_or_bbcode_to_text(data.get("ilanMetni") or "")
        category_hint = str(data.get("ilanTuru") or "")

        sections: list[str] = []
        header_lines = [
            f"Kurum: {institution}" if institution else "",
            f"İlan Başlığı: {title}" if title else "",
            f"İlan Türü: {category_hint}" if category_hint else "",
            f"Başvuru Tarihleri: {start_date} - {deadline}" if (start_date or deadline) else "",
        ]
        sections.append("\n".join(line for line in header_lines if line))
        if main_body:
            sections.append("=== GENEL İLAN METNİ ===\n" + main_body)

        cities: set[str] = set()
        sub_count = 0
        try:
            r_sub = client.post(
                f"{self.API_BASE}/altilan/GetAltIlanInfoByIlanIdPublic",
                json={"ilanGuid": guid},
                headers=headers,
                timeout=httpx.Timeout(12.0, connect=6.0),
            )
            if r_sub.status_code == 200:
                sub_items = r_sub.json()
                if isinstance(sub_items, list) and sub_items:
                    sub_count = len(sub_items)
                    sub_chunks: list[str] = ["=== ALT POZİSYONLAR / KADROLAR ==="]
                    for idx, sub in enumerate(sub_items, start=1):
                        sub_title = clean_whitespace(sub.get("ilanBaslik") or sub.get("unvan") or f"Pozisyon {idx}")
                        unvan = clean_whitespace(sub.get("unvan") or "")
                        sub_text = html_or_bbcode_to_text(sub.get("ilanMetni") or "")
                        kont_list = sub.get("kontenjanList") or []
                        kont_parts: list[str] = []
                        for k in kont_list:
                            il = (k.get("il") or "").strip()
                            adet = k.get("kontenjan")
                            if il:
                                cities.add(il)
                                kont_parts.append(f"{il} ({adet})" if adet is not None else il)
                        block = f"\n[{idx}] {sub_title}"
                        if unvan and unvan.lower() != sub_title.lower():
                            block += f" | Unvan: {unvan}"
                        if kont_parts:
                            block += f"\nKontenjanlar: {', '.join(kont_parts)}"
                        if sub_text:
                            block += f"\n{sub_text}"
                        sub_chunks.append(block)
                    sections.append("\n".join(sub_chunks))
        except Exception:
            pass

        return {
            "institution": institution,
            "title": title,
            "start_date": start_date,
            "deadline": deadline,
            "category_hint": category_hint,
            "cities": sorted(cities),
            "sub_count": sub_count,
            "text": clean_whitespace("\n\n".join(s for s in sections if s)),
        }

    @staticmethod
    def _fmt_iso_date(val: str) -> str:
        if not val:
            return ""
        m = re.match(r"(\d{4}-\d{2}-\d{2})", str(val))
        return m.group(1) if m else str(val)[:16]
