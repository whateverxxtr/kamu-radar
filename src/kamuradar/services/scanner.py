"""End-to-end scan, analyze, deadline reminder, and notify orchestration pipeline."""

from __future__ import annotations

from typing import Callable

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.core.database import Database, utc_now_iso
from kamuradar.core.models import (
    AppSettings,
    EligibilityAnalysis,
    ScanSummary,
    SourceScanResult,
)
from kamuradar.scrapers.registry import get_enabled_scrapers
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

        source_results: list[SourceScanResult] = []
        total_fetched = 0
        total_new = 0
        collected_followups: list[dict[str, str]] = []

        for scraper in scrapers:
            if progress:
                progress(f"Taranıyor: {scraper.display_name}...")
            try:
                scraper.reset_followup_notices()
                postings = scraper.fetch(settings, progress=progress)
                new_in_source = 0
                for job in postings:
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

        # Match follow-up notices (düzeltme, ek süre, iptal, mülakat, sonuç) against favori/basvuruldu jobs
        new_followups = match_and_record_followups(self.db, collected_followups)
        followup_count = len(new_followups)

        # Analyze active pending/new postings
        engine = EligibilityEngine(settings)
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

    def reanalyze_job(self, job_id: int) -> EligibilityAnalysis | None:
        item = self.db.get_job(job_id)
        if not item:
            return None
        settings = self.db.get_settings()
        profile = self.db.get_profile()
        engine = EligibilityEngine(settings)
        analysis = engine.analyze(item.job, profile)
        self.db.save_analysis(analysis)
        return analysis
