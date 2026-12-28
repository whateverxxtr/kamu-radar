"""Scraper for Basın İlan Kurumu ilan.gov.tr (Kamu - Akademik Personel)."""

from __future__ import annotations

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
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


class IlanGovScraper(BaseScraper):
    source_id = "ilan_gov"
    display_name = "Basın İlan Kurumu (ilan.gov.tr)"
    homepage_url = "https://www.ilan.gov.tr/ilan/kategori/12/kamu-akademik-personel"
    description = "ilan.gov.tr Kamu ve Akademik Personel ilanları (Türkiye IP'si gerekir)"

    API_FILTER_URL = "https://www.ilan.gov.tr/api/api/services/app/Ad/AdsByFilter"
    API_DETAIL_URL = "https://www.ilan.gov.tr/api/api/services/app/AdDetail/GetAdDetail"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        if progress:
            progress("ilan.gov.tr kamu ve akademik ilanları sorgulanıyor...")

        size = max(5, min(50, settings.max_jobs_per_source))
        with build_http_client(timeout=20.0) as client:
            try:
                client.get(self.homepage_url)
            except Exception:
                pass

            payload = {
                "keys": {
                    "ats": ["12"],
                    "currentPage": ["1"],
                    "size": [str(size)],
                },
                "searchVM": {
                    "skipCount": 0,
                    "maxResultCount": size,
                },
            }
            headers = {
                "Content-Type": "application/json-patch+json",
                "Accept": "application/json, text/plain, */*",
                "Origin": "https://www.ilan.gov.tr",
                "Referer": self.homepage_url,
            }
            resp = client.post(self.API_FILTER_URL, json=payload, headers=headers)
            if resp.status_code == 403:
                raise RuntimeError(
                    "ilan.gov.tr API 403 döndürdü (bölge/WAF kısıtı — Türkiye IP'si ile tekrar deneyin)."
                )
            resp.raise_for_status()
            data = resp.json()
            result = data.get("result") or {}
            ads = result.get("ads") or []

            postings: list[JobPosting] = []
            for idx, ad in enumerate(ads[:size], start=1):
                ad_id = str(ad.get("id") or ad.get("adNo") or "")
                if not ad_id:
                    continue
                title = str(ad.get("title") or "").strip()
                institution = str(ad.get("advertiserName") or "").strip()
                city = str(ad.get("addressCityName") or "").strip()
                published_at = str(ad.get("publishStartDate") or "")[:10]
                slug_url = str(ad.get("urlStr") or "").strip()
                full_url = (
                    f"https://www.ilan.gov.tr{slug_url}"
                    if slug_url.startswith("/")
                    else (slug_url or f"https://www.ilan.gov.tr/ilan/{ad_id}/")
                )

                raw_text = title
                if progress and (idx == 1 or idx % 5 == 0):
                    progress(f"ilan.gov.tr detayları alınıyor ({idx}/{len(ads)})...")
                try:
                    det = client.get(
                        self.API_DETAIL_URL,
                        params={"id": ad_id},
                        headers={"Accept": "application/json", "Referer": full_url},
                        timeout=10.0,
                    )
                    if det.status_code == 200:
                        dres = (det.json().get("result") or {})
                        content_html = dres.get("content") or dres.get("description") or ""
                        if content_html:
                            raw_text = html_or_bbcode_to_text(content_html)
                except Exception:
                    pass

                deadline = extract_deadline_hint(raw_text)
                deadline_iso = normalize_deadline_iso(deadline)
                if settings.hide_expired and not is_deadline_active(deadline_iso):
                    continue
                category = classify_job_category(title, str(ad.get("adTypeName") or ""), raw_text)

                postings.append(
                    JobPosting(
                        source=self.source_id,
                        external_id=ad_id,
                        title=title or "ilan.gov.tr Kamu İlanı",
                        institution=institution,
                        url=full_url,
                        category=category,
                        city=city,
                        published_at=published_at,
                        deadline=deadline,
                        deadline_iso=deadline_iso,
                        summary=raw_text[:350],
                        raw_text=raw_text,
                        metadata={"ad_no": ad.get("adNo")},
                    )
                )

            return postings
