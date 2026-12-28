"""End-to-end scan, correction merge, PDF/OCR refetch, analyze, deadline reminder, and notify pipeline."""

from __future__ import annotations

import re
from typing import Callable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.core.database import Database, utc_now_iso
from kamuradar.core.models import (
    AppSettings,
    EligibilityAnalysis,
    ScanSummary,
    SourceScanResult,
)
from kamuradar.core.text_utils import (
    clean_whitespace,
    configure_ocr_runtime,
    extract_deadline_hint,
    extract_text_from_image_bytes,
    extract_text_from_pdf_bytes,
    normalize_deadline_iso,
)
from kamuradar.scrapers.base import build_http_client
from kamuradar.scrapers.registry import get_enabled_scrapers
from kamuradar.services.correction_merger import (
    auto_merge_existing_corrections,
    find_best_original_job,
    is_correction_announcement,
    merge_correction_into_job,
)
from kamuradar.services.followup_tracker import (
    classify_followup_type,
    is_followup_title,
    match_and_record_followups,
)
from kamuradar.services.notifier import DesktopNotifier


StatusCallback = Callable[[str], None]


class ScanService:
    """Shared pipeline used by GUI, REST API, and headless systemd timer CLI."""

    def __init__(
        self,
        db: Database,
        notifier: DesktopNotifier | None = None,
    ) -> None:
        self.db = db
        self._explicit_notifier = notifier

    def _get_notifier(self, settings: AppSettings) -> DesktopNotifier:
        if self._explicit_notifier is not None:
            return self._explicit_notifier
        return DesktopNotifier(
            ntfy_url=settings.ntfy_url,
            telegram_bot_token=settings.telegram_bot_token,
            telegram_chat_id=settings.telegram_chat_id,
            discord_webhook_url=settings.discord_webhook_url,
        )

    @staticmethod
    def _configure_ocr_from_settings(settings: AppSettings, engine: EligibilityEngine | None = None) -> None:
        model = settings.ollama_model
        use_vision = False
        if settings.use_ollama and settings.enable_pdf_ocr:
            if engine is not None:
                ready, _ = engine.ensure_ollama_ready()
                if ready:
                    model = engine.active_model or settings.ollama_model
                    use_vision = True
            else:
                use_vision = bool(settings.ollama_url and settings.ollama_model)
        configure_ocr_runtime(
            ollama_url=settings.ollama_url,
            ollama_model=model,
            use_ollama_vision=use_vision,
        )

    def run_scan(
        self,
        *,
        progress: StatusCallback | None = None,
        notify: bool = True,
        analyze_limit: int = 40,
        reanalyze_all: bool = False,
    ) -> ScanSummary:
        started_at = utc_now_iso()
        settings = self.db.get_settings()
        profile = self.db.get_profile()
        scrapers = get_enabled_scrapers(settings.enabled_sources)
        notifier = self._get_notifier(settings)
        engine = EligibilityEngine(settings)
        self._configure_ocr_from_settings(settings, engine)

        source_results: list[SourceScanResult] = []
        total_fetched = 0
        total_new = 0
        merged_corrections = 0
        collected_followups: list[dict[str, str]] = []

        for scraper in scrapers:
            if progress:
                progress(f"Taranıyor: {scraper.display_name}...")
            try:
                scraper.reset_followup_notices()
                postings = scraper.fetch(settings, progress=progress)
                new_in_source = 0
                for job in postings:
                    # Automatically merge correction/extension announcements into matching past/active original job
                    if is_correction_announcement(job.title, job.raw_text):
                        target_item = find_best_original_job(self.db, job)
                        if target_item and target_item.job.id is not None:
                            ok_merge, _msg = merge_correction_into_job(
                                self.db,
                                target_item.job.id,
                                job,
                            )
                            if ok_merge:
                                merged_corrections += 1
                            continue

                    job_id, is_new, _changed = self.db.upsert_job(job)
                    job.id = job_id
                    if is_new:
                        new_in_source += 1
                    # Also treat fetched postings mentioning ek süre / düzeltme as potential follow-ups
                    if is_followup_title(job.title):
                        collected_followups.append(
                            {
                                "source": job.source,
                                "title": job.title,
                                "url": job.url,
                                "institution": job.institution,
                                "alert_type": classify_followup_type(job.title),
                            }
                        )
                if scraper.last_followup_notices:
                    collected_followups.extend(scraper.last_followup_notices)
                total_fetched += len(postings)
                total_new += new_in_source
                source_results.append(
                    SourceScanResult(
                        source=scraper.source_id,
                        source_name=scraper.display_name,
                        ok=True,
                        fetched_count=len(postings),
                        new_count=new_in_source,
                    )
                )
            except Exception as exc:
                source_results.append(
                    SourceScanResult(
                        source=scraper.source_id,
                        source_name=scraper.display_name,
                        ok=False,
                        error=str(exc),
                    )
                )

        # Post-scan sweep: fold any cross-portal or previously unmerged correction ads into original jobs
        extra_merges = auto_merge_existing_corrections(self.db)
        merged_corrections += len(extra_merges)

        # Match follow-up notices (düzeltme, ek süre, iptal, mülakat, sonuç) against favori/basvuruldu jobs
        new_followups = match_and_record_followups(self.db, collected_followups)
        followup_count = len(new_followups)

        # Analyze active pending/new postings
        jobs_to_analyze = self.db.list_jobs_needing_analysis(
            limit=analyze_limit,
            force_all=reanalyze_all,
            active_only=settings.hide_expired,
        )
        analyzed_count = 0
        eligible_count = 0

        for idx, job in enumerate(jobs_to_analyze, start=1):
            if progress:
                progress(
                    f"Uygunluk analizi ({idx}/{len(jobs_to_analyze)}): {job.title[:50]}..."
                )
            analysis = engine.analyze(job, profile)
            self.db.save_analysis(analysis)
            analyzed_count += 1
            if analysis.verdict == "uygun":
                eligible_count += 1

        # Send desktop/ntfy/Telegram/Discord notifications for newly matched active postings
        notified_count = 0
        reminded_count = 0
        if notify and settings.desktop_notifications:
            unnotified = self.db.get_unnotified_eligible_jobs(
                settings.notify_verdicts, settings.min_notify_score
            )
            if unnotified:
                if progress:
                    progress(f"{len(unnotified)} uygun ilan için bildirim gönderiliyor...")
                sent = notifier.notify_eligible_jobs(unnotified)
                if sent > 0:
                    self.db.mark_notified([item.job.id for item in unnotified if item.job.id is not None])
                    notified_count = len(unnotified)

            # 3-day & 1-day deadline reminders for favorite/eligible postings
            if settings.deadline_reminders:
                reminders = self.db.get_jobs_needing_deadline_reminder(thresholds=(3, 1))
                if reminders:
                    if progress:
                        progress(f"{len(reminders)} ilan için son başvuru hatırlatıcısı gönderiliyor...")
                    sent_pairs = notifier.notify_deadline_reminders(reminders)
                    for job_id, th in sent_pairs:
                        self.db.mark_deadline_reminded(job_id, th)
                    reminded_count = len(sent_pairs)

            # Follow-up alerts for favorited/applied postings
            if new_followups:
                if progress:
                    progress(f"{len(new_followups)} takip ilanı için güncelleme/mülakat bildirimi gönderiliyor...")
                sent_followup_ids = notifier.notify_followup_alerts(new_followups)
                if sent_followup_ids:
                    self.db.mark_followup_alerts_notified(sent_followup_ids)

        finished_at = utc_now_iso()
        summary = ScanSummary(
            started_at=started_at,
            finished_at=finished_at,
            source_results=source_results,
            total_fetched=total_fetched,
            total_new=total_new,
            analyzed_count=analyzed_count,
            eligible_count=eligible_count,
            notified_count=notified_count,
            reminded_count=reminded_count,
            followup_count=followup_count,
            merged_corrections=merged_corrections,
        )
        self.db.record_scan_log(
            started_at=started_at,
            finished_at=finished_at,
            total_fetched=total_fetched,
            total_new=total_new,
            analyzed_count=analyzed_count,
            eligible_count=eligible_count,
            notified_count=notified_count,
            details={
                "reminded_count": reminded_count,
                "followup_count": followup_count,
                "merged_corrections": merged_corrections,
                "sources": [
                    {
                        "source": sr.source,
                        "ok": sr.ok,
                        "fetched": sr.fetched_count,
                        "new": sr.new_count,
                        "error": sr.error,
                    }
                    for sr in source_results
                ],
            },
        )
        return summary

    def refetch_job_text(
        self,
        job_id: int,
        *,
        progress: StatusCallback | None = None,
    ) -> tuple[bool, str, EligibilityAnalysis | None]:
        """Re-download PDF(s)/page/embedded images for a job with full per-page & vision OCR, then re-analyze."""
        item = self.db.get_job(job_id)
        if not item:
            return False, "İlan bulunamadı.", None
        job = item.job
        settings = self.db.get_settings()
        profile = self.db.get_profile()
        engine = EligibilityEngine(settings)
        self._configure_ocr_from_settings(settings, engine)

        urls_to_check: list[str] = list(dict.fromkeys([*(job.pdf_urls or []), *([job.url] if job.url else [])]))
        if not urls_to_check:
            return False, "Bu ilan için indirilecek PDF veya sayfa bağlantısı yok.", None

        if progress:
            progress(f"PDF / OCR yeniden okunuyor: {job.title[:50]}...")

        chunks: list[str] = []
        discovered_pdfs: list[str] = list(job.pdf_urls or [])
        discovered_imgs: list[str] = []

        with build_http_client(timeout=45.0) as client:
            for target_url in urls_to_check[:4]:
                try:
                    resp = client.get(target_url, headers={"Referer": job.url or target_url})
                    if resp.status_code != 200 or not resp.content:
                        continue
                    ct = (resp.headers.get("content-type") or "").lower()
                    raw = resp.content
                    if raw.startswith(b"%PDF") or "application/pdf" in ct:
                        if target_url not in discovered_pdfs:
                            discovered_pdfs.append(target_url)
                        pdf_txt = extract_text_from_pdf_bytes(
                            raw,
                            max_pages=35,
                            enable_ocr=True,
                            max_ocr_pages=15,
                        )
                        if pdf_txt:
                            chunks.append(pdf_txt)
                    elif ct.startswith("image/") or raw.startswith((b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n")):
                        img_txt = extract_text_from_image_bytes(raw)
                        if img_txt:
                            chunks.append(img_txt)
                    else:
                        # HTML wrapper: find PDF or announcement image links inside
                        soup = BeautifulSoup(resp.text, "lxml")
                        for tag in soup.find_all(["a", "iframe", "embed", "object"]):
                            href = tag.get("href") or tag.get("src") or tag.get("data") or ""
                            low_h = href.lower()
                            if ".pdf" in low_h or "dosyaindir" in low_h or "ilandetay" in low_h:
                                full_u = urljoin(target_url, href.strip())
                                if full_u != target_url and full_u not in discovered_pdfs:
                                    discovered_pdfs.append(full_u)
                            elif any(low_h.endswith(ext) for ext in (".jpg", ".jpeg", ".png", ".webp")):
                                full_i = urljoin(target_url, href.strip())
                                if full_i not in discovered_imgs:
                                    discovered_imgs.append(full_i)
                        for img in soup.find_all("img", src=True):
                            src = (img.get("src") or "").strip()
                            low_s = src.lower()
                            if not src or src.startswith("data:") or any(
                                skip in low_s for skip in ("logo", "icon", "favicon", "banner", "flag", "sprite", "svg")
                            ):
                                continue
                            full_i = urljoin(target_url, src)
                            if full_i not in discovered_imgs:
                                discovered_imgs.append(full_i)

                        for noise in soup(["script", "style", "nav", "header", "footer"]):
                            noise.decompose()
                        main = (
                            soup.find("main")
                            or soup.find("article")
                            or soup.find("div", id=re.compile("content|ilan|detay", re.I))
                            or soup.body
                        )
                        if main:
                            body_txt = clean_whitespace(main.get_text("\n", strip=True))
                            if len(body_txt) > 80:
                                chunks.append(body_txt)
                except Exception:
                    continue

            # Fetch any newly discovered PDFs not yet in urls_to_check
            for pdf_url in discovered_pdfs[:4]:
                if pdf_url in urls_to_check:
                    continue
                try:
                    pr = client.get(pdf_url, headers={"Referer": job.url or pdf_url})
                    if pr.status_code == 200 and (
                        pr.content.startswith(b"%PDF")
                        or "application/pdf" in (pr.headers.get("content-type") or "").lower()
                    ):
                        ptxt = extract_text_from_pdf_bytes(
                            pr.content, max_pages=35, enable_ocr=True, max_ocr_pages=15
                        )
                        if ptxt:
                            chunks.append(ptxt)
                except Exception:
                    continue

            combined_so_far = clean_whitespace("\n\n".join(chunks))
            if len(combined_so_far) < 350 and discovered_imgs:
                for img_url in discovered_imgs[:3]:
                    try:
                        ir = client.get(img_url, headers={"Referer": job.url or img_url}, timeout=15.0)
                        if ir.status_code == 200 and len(ir.content) >= 8192:
                            itxt = extract_text_from_image_bytes(ir.content)
                            if itxt:
                                chunks.append(itxt)
                    except Exception:
                        continue

        extracted = clean_whitespace("\n\n".join(chunks))
        old_raw = (job.raw_text or "").strip()

        # Preserve any previously merged correction blocks when refreshing the base PDF text
        if "DÜZELTME / GÜNCELLEME İLANI" in old_raw and "DÜZELTME / GÜNCELLEME İLANI" not in extracted:
            idx = old_raw.find("DÜZELTME / GÜNCELLEME İLANI")
            if idx >= 0 and extracted:
                sep_start = old_raw.rfind("\n====", 0, idx)
                tail = old_raw[sep_start:].strip() if sep_start >= 0 else old_raw[idx:]
                extracted = clean_whitespace(extracted + "\n\n" + tail)

        if not extracted or (len(extracted) <= len(old_raw) and len(old_raw) >= 220):
            analysis = engine.analyze(job, profile)
            self.db.save_analysis(analysis)
            if len(old_raw) < 220:
                return (
                    False,
                    "PDF/görsel indirildi ancak okunabilir metin çıkarılamadı (tesseract/poppler veya Vision destekli Ollama modeli gerekli).",
                    analysis,
                )
            return True, "Mevcut tam metin zaten eksiksiz; yeniden analiz edildi.", analysis

        dl_raw = job.deadline or extract_deadline_hint(extracted)
        dl_iso = job.deadline_iso or normalize_deadline_iso(dl_raw)
        self.db.update_job_content(
            job_id,
            raw_text=extracted[:60000],
            summary=extracted[:400],
            pdf_urls=discovered_pdfs[:8],
            deadline=dl_raw,
            deadline_iso=dl_iso,
            reset_analysis=True,
        )
        refreshed = self.db.get_job(job_id)
        if not refreshed:
            return False, "İlan güncellenemedi.", None
        if progress:
            progress(f"Yeni metin ({len(extracted)} karakter) analiz ediliyor...")
        analysis = engine.analyze(refreshed.job, profile)
        self.db.save_analysis(analysis)
        return True, f"PDF / OCR ile {len(extracted):,} karakter metin okundu ve analiz edildi.".replace(",", "."), analysis

    def reanalyze_job(self, job_id: int) -> EligibilityAnalysis | None:
        item = self.db.get_job(job_id)
        if not item:
            return None
        settings = self.db.get_settings()
        profile = self.db.get_profile()
        # Automatically attempt PDF/OCR refetch if this job currently suffers from missing/short text
        if (
            settings.enable_pdf_ocr
            and len((item.job.raw_text or "").strip()) < 350
            and (item.job.pdf_urls or item.job.url)
        ):
            try:
                _ok, _msg, refetched_analysis = self.refetch_job_text(job_id)
                if refetched_analysis is not None:
                    return refetched_analysis
            except Exception:
                pass
        engine = EligibilityEngine(settings)
        self._configure_ocr_from_settings(settings, engine)
        analysis = engine.analyze(item.job, profile)
        self.db.save_analysis(analysis)
        return analysis

