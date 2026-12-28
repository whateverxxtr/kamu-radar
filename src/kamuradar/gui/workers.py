"""Background QThread workers so network scraping and local Ollama inference never freeze the UI."""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal

from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.core.database import Database
from kamuradar.core.models import EligibilityAnalysis, ScanSummary
from kamuradar.services.scanner import ScanService


class ScanWorker(QThread):
    progress_changed = Signal(str)
    scan_finished = Signal(object)  # ScanSummary
    scan_failed = Signal(str)

    def __init__(
        self,
        db_path: str,
        *,
        notify: bool = True,
        reanalyze_all: bool = False,
        analyze_limit: int = 50,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.notify = notify
        self.reanalyze_all = reanalyze_all
        self.analyze_limit = analyze_limit

    def run(self) -> None:
        try:
            db = Database(self.db_path)
            service = ScanService(db)
            summary: ScanSummary = service.run_scan(
                progress=self.progress_changed.emit,
                notify=self.notify,
                analyze_limit=self.analyze_limit,
                reanalyze_all=self.reanalyze_all,
            )
            self.scan_finished.emit(summary)
        except Exception as exc:
            self.scan_failed.emit(str(exc))


class ReanalyzeJobWorker(QThread):
    finished_job = Signal(int, object)
    failed = Signal(str)

    def __init__(self, db_path: str, job_id: int) -> None:
        super().__init__()
        self.db_path = db_path
        self.job_id = job_id

    def run(self) -> None:
        try:
            db = Database(self.db_path)
            service = ScanService(db)
            analysis: EligibilityAnalysis | None = service.reanalyze_job(self.job_id)
            self.finished_job.emit(self.job_id, analysis)
        except Exception as exc:
            self.failed.emit(str(exc))


class RefetchOcrWorker(QThread):
    progress_changed = Signal(str)
    finished_refetch = Signal(int, bool, str, object)  # job_id, ok, message, analysis
    failed = Signal(str)

    def __init__(self, db_path: str, job_id: int) -> None:
        super().__init__()
        self.db_path = db_path
        self.job_id = job_id

    def run(self) -> None:
        try:
            db = Database(self.db_path)
            service = ScanService(db)
            ok, msg, analysis = service.refetch_job_text(
                self.job_id,
                progress=self.progress_changed.emit,
            )
            self.finished_refetch.emit(self.job_id, ok, msg, analysis)
        except Exception as exc:
            self.failed.emit(str(exc))


class ReanalyzeAllWorker(QThread):
    progress_changed = Signal(str)
    finished_all = Signal(int, int)
    failed = Signal(str)

    def __init__(self, db_path: str, limit: int = 80) -> None:
        super().__init__()
        self.db_path = db_path
        self.limit = limit

    def run(self) -> None:
        try:
            db = Database(self.db_path)
            settings = db.get_settings()
            profile = db.get_profile()
            jobs = db.list_jobs_needing_analysis(
                limit=self.limit, force_all=True, active_only=settings.hide_expired
            )
            engine = EligibilityEngine(settings)
            analyzed = 0
            eligible = 0
            for idx, job in enumerate(jobs, start=1):
                self.progress_changed.emit(
                    f"Yeniden analiz ({idx}/{len(jobs)}): {job.title[:48]}..."
                )
                analysis = engine.analyze(job, profile)
                db.save_analysis(analysis)
                analyzed += 1
                if analysis.verdict == "uygun":
                    eligible += 1
            self.finished_all.emit(analyzed, eligible)
        except Exception as exc:
            self.failed.emit(str(exc))


class JobChatWorker(QThread):
    answered = Signal(int, str, str)  # job_id, question, answer
    failed = Signal(str)

    def __init__(
        self,
        db_path: str,
        job_id: int,
        question: str,
        history: list[dict[str, str]],
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.job_id = job_id
        self.question = question
        self.history = list(history)

    def run(self) -> None:
        try:
            db = Database(self.db_path)
            item = db.get_job(self.job_id)
            if not item:
                self.failed.emit("İlan bulunamadı.")
                return
            engine = EligibilityEngine(db.get_settings())
            answer = engine.ask_question(
                item.job,
                db.get_profile(),
                self.question,
                history=self.history,
            )
            self.answered.emit(self.job_id, self.question, answer)
        except Exception as exc:
            self.failed.emit(str(exc))


class OllamaCheckWorker(QThread):
    checked = Signal(bool, str, list)

    def __init__(self, base_url: str) -> None:
        super().__init__()
        self.base_url = base_url

    def run(self) -> None:
        client = OllamaClient(base_url=self.base_url)
        ok, msg, models = client.health_check()
        self.checked.emit(ok, msg, models)


class UpdateCheckWorker(QThread):
    checked = Signal(object)  # UpdateCheckResult

    def run(self) -> None:
        from kamuradar.services.updater import check_for_updates

        result = check_for_updates()
        self.checked.emit(result)


class UpdateApplyWorker(QThread):
    progress_changed = Signal(str)
    finished_update = Signal(object)  # UpdateApplyResult

    def __init__(self, *, force: bool = False, check_result=None) -> None:
        super().__init__()
        self.force = force
        self.check_result = check_result

    def run(self) -> None:
        from kamuradar.services.updater import apply_update

        result = apply_update(
            progress=self.progress_changed.emit,
            force=self.force,
            check_result=self.check_result,
        )
        self.finished_update.emit(result)
