"""Scraper for İŞKUR Açık Kamu İş İlanları (esube.iskur.gov.tr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    is_deadline_active,
    normalize_deadline_iso,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_POPUP_URL_RE = re.compile(r"PopupJobDetails\(['\"]([^'\"]+)['\"]")
_CITY_RE = re.compile(r"Çalışma Yeri:\s*([^/)]+)", re.IGNORECASE)


class IskurScraper(BaseScraper):
    source_id = "iskur"
    display_name = "İŞKUR Kamu İş İlanları"
    homepage_url = "https://esube.iskur.gov.tr/Istihdam/AcikIsIlanAra.aspx"
    description = "İŞKUR üzerinden yayınlanan sürekli/geçici kamu işçi ve büro işçisi ilanları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        if progress:
            progress("İŞKUR Kamu açık iş ilanları sorgulanıyor...")

        with build_http_client(timeout=20.0) as client:
            r0 = client.get(self.homepage_url)
            r0.raise_for_status()
            form_data = self._build_search_form(r0.text)
            r1 = client.post(self.homepage_url, data=form_data)
            r1.raise_for_status()

            entries = self._parse_result_rows(r1.text)

        if settings.hide_expired:
            entries = [e for e in entries if is_deadline_active(e["deadline_iso"])]

        limit = max(1, min(25, settings.max_jobs_per_source))
        entries = entries[:limit]
        if not entries:
            return []

        if progress:
            progress(f"İŞKUR'dan {len(entries)} kamu ilanının detayları alınıyor...")

        postings: list[JobPosting] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(self._enrich_entry, entry): idx
                for idx, entry in enumerate(entries)
            }
            ordered: list[tuple[int, JobPosting]] = []
            for fut in as_completed(futs):
                idx = futs[fut]
                try:
                    ordered.append((idx, fut.result()))
                except Exception:
                    continue
            ordered.sort(key=lambda x: x[0])
            postings = [j for _, j in ordered]

        return postings

    @staticmethod
    def _build_search_form(html_text: str) -> dict[str, str]:
        soup = BeautifulSoup(html_text, "lxml")
        form_data: dict[str, str] = {}
        for inp in soup.find_all("input"):
            name = inp.get("name")
            if not name:
                continue
            itype = (inp.get("type") or "text").lower()
            if itype in ("hidden", "text"):
                form_data[name] = inp.get("value") or ""
            elif itype in ("checkbox", "radio") and inp.has_attr("checked"):
                form_data[name] = inp.get("value") or "on"
        form_data["ctl04$IsyeriTuruRadios"] = "kamuRadio"
        form_data["__EVENTTARGET"] = "ctl04$ctlAcikIsPageCommand$CommandItem_Search"
        form_data["__EVENTARGUMENT"] = ""
        return form_data

    def _parse_result_rows(self, html_text: str) -> list[dict[str, str]]:
        soup = BeautifulSoup(html_text, "lxml")
        entries: list[dict[str, str]] = []
        seen_ids: set[str] = set()

        for tr in soup.select("table tr"):
            title_link = tr.find("a", id=re.compile(r"flag_\d+"))
            if not title_link:
                continue
            id_match = re.search(r"flag_(\d+)", title_link.get("id") or "")
            ilan_no = id_match.group(1) if id_match else ""
            if not ilan_no or ilan_no in seen_ids:
                continue
            seen_ids.add(ilan_no)

            title = " ".join(title_link.get_text(" ", strip=True).split())
            onclick = title_link.get("onclick") or ""
            m_url = _POPUP_URL_RE.search(onclick)
            detail_url = (
                urljoin("https://esube.iskur.gov.tr", m_url.group(1))
                if m_url
                else self.homepage_url
            )

            inst_el = tr.find("span", id=re.compile(r"ctlIsverenDL$"))
            institution = " ".join(inst_el.get_text(" ", strip=True).split()) if inst_el else "Kamu Kurumu"

            periyot_el = tr.find("span", id=re.compile(r"ctlCalismaPeriyotDL$"))
            sekli_el = tr.find("span", id=re.compile(r"ctlCalismaSekliDL$"))
            adet_el = tr.find("span", id=re.compile(r"Label9$"))
            yer_el = tr.find("span", id=re.compile(r"ctlCalismaYeriDL$"))
            dead_el = tr.find("span", id=re.compile(r"ctlSonBasvuruTarihi$"))

            periyot = periyot_el.get_text(strip=True) if periyot_el else ""
            sekli = sekli_el.get_text(strip=True) if sekli_el else ""
            adet = adet_el.get_text(strip=True) if adet_el else ""
            yer_raw = " ".join(yer_el.get_text(" ", strip=True).split()) if yer_el else ""
            deadline = dead_el.get_text(strip=True) if dead_el else ""
            deadline_iso = normalize_deadline_iso(deadline)

            m_city = _CITY_RE.search(yer_raw)
            if m_city:
                raw_city = m_city.group(1).strip()
                # Turkish-aware capitalization (AĞRI -> Ağrı, İSTANBUL -> İstanbul)
                from kamuradar.core.text_utils import tr_lower

                low_city = tr_lower(raw_city)
                city = (raw_city[:1] + low_city[1:]) if raw_city else ""
            else:
                city = ""

            special_tags: list[str] = []
            if tr.find("img", id=re.compile(r"ctlEngelGif$")):
                special_tags.append("Engelli Kadrosu")
            if tr.find("img", id=re.compile(r"ctlEskiHukumluGif$")):
                special_tags.append("Eski Hükümlü / TMY")

            full_title = title
            if adet:
                full_title = f"{title} ({adet} Açık Pozisyon)"
            if special_tags:
                full_title += f" [{' / '.join(special_tags)}]"

            summary_parts = [
                f"İŞKUR İlan No: {ilan_no}",
                f"Kurum: {institution}",
                f"Çalışma Türü: Kamu / {periyot} / {sekli}".strip(" /"),
                f"Yer: {yer_raw}" if yer_raw else "",
                f"Son Başvuru: {deadline}" if deadline else "",
            ]
            entries.append(
                {
                    "external_id": ilan_no,
                    "title": full_title,
                    "institution": institution,
                    "url": detail_url,
                    "city": city,
                    "deadline": deadline,
                    "deadline_iso": deadline_iso,
                    "summary": "\n".join(p for p in summary_parts if p),
                    "special_tags": ", ".join(special_tags),
                }
            )
        return entries

    def _enrich_entry(self, entry: dict[str, str]) -> JobPosting:
        raw_text = entry["summary"]
        if entry["url"] and "AcikIsIlanDetay.aspx" in entry["url"]:
            try:
                with build_http_client(timeout=12.0) as client:
                    resp = client.get(entry["url"])
                    if resp.status_code == 200:
                        soup = BeautifulSoup(resp.text, "lxml")
                        for s in soup(["script", "style", "noscript"]):
                            s.decompose()
                        body = clean_whitespace(soup.get_text("\n"))
                        # Strip login modal preamble if present
                        marker = "Genel Hususlar ve Özel Şartlar"
                        if marker in body:
                            body = body[body.index(marker) :]
                        if body:
                            raw_text = f"{entry['summary']}\n\n{body}"
            except Exception:
                pass

        category = classify_job_category(entry["title"], "Kamu İşçi", raw_text)
        return JobPosting(
            source=self.source_id,
            external_id=entry["external_id"],
            title=entry["title"],
            institution=entry["institution"],
            url=entry["url"],
            category=category,
            city=entry["city"],
            deadline=entry["deadline"],
            deadline_iso=entry["deadline_iso"],
            summary=entry["summary"][:350],
            raw_text=raw_text,
            metadata={"iskur_ilan_no": entry["external_id"], "special_tags": entry["special_tags"]},
        )
