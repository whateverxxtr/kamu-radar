"""Scraper for TÜBİTAK Kariyer Portalı (kariyer.tubitak.gov.tr / kariyer-backend.tubitak.gov.tr)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from kamuradar.core.models import AppSettings, JobPosting
from kamuradar.core.text_utils import (
    classify_job_category,
    clean_whitespace,
    is_deadline_active,
    normalize_deadline_iso,
)
from kamuradar.scrapers.base import BaseScraper, ProgressCallback, build_http_client


_BACKEND_BASE = "https://kariyer-backend.tubitak.gov.tr"
_FRONTEND_BASE = "https://kariyer.tubitak.gov.tr"


def _first_str(obj: dict[str, Any], *keys: str) -> str:
    for k in keys:
        val = obj.get(k)
        if val is None:
            continue
        if isinstance(val, dict):
            nested = val.get("ad") or val.get("adi") or val.get("name") or val.get("tanim")
            if nested:
                return str(nested).strip()
        s = str(val).strip()
        if s:
            return s
    return ""


def _flatten_strings(payload: Any) -> list[str]:
    out: list[str] = []
    if isinstance(payload, list):
        for item in payload:
            out.extend(_flatten_strings(item))
    elif isinstance(payload, dict):
        preferred = (
            "bolumAdi",
            "bolum",
            "sartBolum",
            "ozelKosul",
            "kosul",
            "aciklama",
            "tanim",
            "ogrenimDurumu",
            "ogrenimAdi",
            "yabanciDil",
            "sinavAdi",
            "tecrube",
            "ad",
            "adi",
            "baslik",
        )
        matched = False
        for k in preferred:
            v = payload.get(k)
            if isinstance(v, str) and v.strip():
                out.append(v.strip())
                matched = True
            elif isinstance(v, dict):
                out.extend(_flatten_strings(v))
                matched = True
        if not matched:
            for k, v in payload.items():
                if "id" in k.lower() or "tarih" in k.lower():
                    continue
                if isinstance(v, str) and len(v.strip()) >= 3:
                    out.append(v.strip())
    elif isinstance(payload, str) and payload.strip():
        out.append(payload.strip())
    return out


class TubitakScraper(BaseScraper):
    source_id = "tubitak"
    display_name = "TÜBİTAK Kariyer (kariyer.tubitak.gov.tr)"
    homepage_url = f"{_FRONTEND_BASE}/"
    description = "TÜBİTAK BİLGEM, SAGE, UZAY, MAM, ULAKBİM ve enstitü araştırmacı/mühendis/teknisyen alımları"

    def fetch(
        self,
        settings: AppSettings,
        progress: ProgressCallback | None = None,
    ) -> list[JobPosting]:
        self.reset_followup_notices()
        if progress:
            progress("TÜBİTAK Kariyer ilanları kontrol ediliyor...")

        headers = {
            "Origin": _FRONTEND_BASE,
            "Referer": f"{_FRONTEND_BASE}/",
            "Accept": "application/json, text/plain, */*",
        }

        with build_http_client(timeout=20.0) as client:
            resp = client.get(f"{_BACKEND_BASE}/anaSayfa/YayindakiIlanlar", headers=headers)
            resp.raise_for_status()
            raw_list = resp.json()
            if not isinstance(raw_list, list):
                raw_list = []

            # Also check public announcements for follow-ups (sonuç, mülakat, ek süre)
            try:
                duy_resp = client.get(f"{_BACKEND_BASE}/anaSayfa/duyuru", headers=headers, timeout=10.0)
                if duy_resp.status_code == 200:
                    duy_data = duy_resp.json()
                    if isinstance(duy_data, list):
                        for d in duy_data[:20]:
                            if isinstance(d, dict):
                                d_title = _first_str(d, "baslik", "duyuruBaslik", "adi", "aciklama")
                                if d_title:
                                    self.record_followup_notice(
                                        title=d_title[:240],
                                        url=f"{_FRONTEND_BASE}/",
                                        institution="TÜBİTAK",
                                    )
            except Exception:
                pass

        items = [x for x in raw_list if isinstance(x, dict)]
        limit = max(1, min(35, settings.max_jobs_per_source))
        items = items[:limit]
        if not items:
            return []

        if progress:
            progress(f"TÜBİTAK'tan {len(items)} aktif ilanın detay şartları okunuyor...")

        ordered: list[tuple[int, JobPosting]] = []
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {
                pool.submit(
                    self._build_posting,
                    item,
                    headers=headers,
                    hide_expired=settings.hide_expired,
                ): idx
                for idx, item in enumerate(items)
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

    def _build_posting(
        self,
        item: dict[str, Any],
        *,
        headers: dict[str, str],
        hide_expired: bool = True,
    ) -> JobPosting | None:
        base_post = self._parse_listing_item(item)
        if base_post is None:
            return None
        if hide_expired and not is_deadline_active(base_post.deadline_iso):
            return None

        detail_id = _first_str(item, "ilanDetayId", "ilanId", "id")
        if detail_id:
            extra_sections = self._fetch_detail_sections(detail_id, headers=headers)
            if extra_sections:
                combined = clean_whitespace(base_post.raw_text + "\n\n" + "\n\n".join(extra_sections))
                base_post.raw_text = combined[:45000]
                base_post.summary = combined[:450]
        return base_post

    def _parse_listing_item(self, item: dict[str, Any]) -> JobPosting | None:
        ilan_id = _first_str(item, "ilanDetayId", "ilanId", "id", "ilanKod", "referansKod")
        if not ilan_id:
            return None

        enstitu = _first_str(item, "enstituAdi", "enstitu", "birimAdi", "birim")
        unvan = _first_str(item, "unvanAdi", "unvan", "pozisyonAdi", "pozisyon", "ilanBaslik", "baslik")
        ref_kod = _first_str(item, "referansKod", "ilanKod")
        city = _first_str(item, "gorevYeri", "ilAdi", "il", "sehir")
        start_raw = _first_str(item, "ilanBaslangicTarih", "baslangicTarihi", "yayinTarihi")
        end_raw = _first_str(item, "ilanBitisTarih", "sonBasvuruTarihi", "bitisTarihi")
        quota = _first_str(item, "personelSayisi", "kontenjan", "kisiSayisi")

        institution = f"TÜBİTAK {enstitu}".strip() if enstitu and "tübitak" not in enstitu.lower() else (enstitu or "TÜBİTAK")
        title_parts = [p for p in (unvan, f"({ref_kod})" if ref_kod else "") if p]
        title = " ".join(title_parts) or f"TÜBİTAK Personel Alım İlanı #{ilan_id}"

        deadline_iso = normalize_deadline_iso(end_raw)
        pub_iso = normalize_deadline_iso(start_raw)

        lines = [
            f"Kurum: {institution}",
            f"Pozisyon / Ünvan: {title}",
        ]
        if city:
            lines.append(f"Görev Yeri: {city}")
        if quota:
            lines.append(f"Alınacak Personel Sayısı: Toplam {quota} kişi")
        if start_raw or end_raw:
            lines.append(f"Başvuru Tarihleri: {start_raw} - {end_raw}")
        desc = _first_str(item, "aciklama", "genelNitelikler", "isTanimi")
        if desc:
            lines.append(desc)
        lines.append("Başvuru Kanalı: TÜBİTAK Kariyer (kariyer.tubitak.gov.tr) online başvuru.")
        raw_text = clean_whitespace("\n".join(lines))

        return JobPosting(
            source=self.source_id,
            external_id=f"tubitak-{ilan_id}",
            title=title[:240],
            institution=institution[:180],
            url=f"{_FRONTEND_BASE}/aday/ilan/ilan-detay/{ilan_id}",
            category=classify_job_category(title, body=raw_text),
            city=city,
            published_at=pub_iso or start_raw,
            application_start=start_raw,
            deadline=end_raw,
            deadline_iso=deadline_iso,
            summary=raw_text[:400],
            raw_text=raw_text,
            metadata={"referans_kod": ref_kod, "quota": quota},
        )

    @staticmethod
    def _fetch_detail_sections(detail_id: str, *, headers: dict[str, str]) -> list[str]:
        endpoints = (
            ("İlan Detayı", "anaSayfa/ilanDetay"),
            ("Aranan Bölümler", "anaSayfa/ilanDetayBolum"),
            ("Öğrenim Durumu", "anaSayfa/ilanDetayOgrenimDurumu"),
            ("Yabancı Dil Şartı", "anaSayfa/ilanDetayYabanciDil"),
            ("Deneyim Şartı", "anaSayfa/ilanDetayTecrube"),
            ("Özel Koşullar", "anaSayfa/ilanDetayOzelKosul"),
        )
        sections: list[str] = []
        try:
            with build_http_client(timeout=15.0) as client:
                for label, path in endpoints:
                    try:
                        r = client.get(f"{_BACKEND_BASE}/{path}/{detail_id}", headers=headers, timeout=10.0)
                        if r.status_code != 200 or len(r.text) <= 2:
                            continue
                        data = r.json()
                        vals = _flatten_strings(data)
                        if vals:
                            dedup = list(dict.fromkeys(vals))
                            sections.append(f"### {label}\n" + "\n".join(f"- {v}" for v in dedup[:40]))
                    except Exception:
                        continue
        except Exception:
            pass
        return sections
