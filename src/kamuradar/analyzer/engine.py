"""Hybrid eligibility analyzer combining deterministic Turkish pre-filtering with Ollama LLM."""

from __future__ import annotations

from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.analyzer.prefilter import build_focused_excerpt, run_prefilter
from kamuradar.core.database import utc_now_iso
from kamuradar.core.models import AppSettings, EligibilityAnalysis, JobPosting, UserProfile


class EligibilityEngine:
    """Evaluates whether a public job posting matches the user's profile."""

    def __init__(self, settings: AppSettings) -> None:
        self.settings = settings
        self.ollama = OllamaClient(
            base_url=settings.ollama_url,
            timeout_sec=settings.ollama_timeout_sec,
        )
        self._ollama_checked = False
        self._ollama_ready = False
        self._ollama_error = ""

    def ensure_ollama_ready(self) -> tuple[bool, str]:
        if not self.settings.use_ollama:
            return False, "Ollama ayarlardan kapalı."
        if not self._ollama_checked:
            ok, msg, models = self.ollama.health_check()
            self._ollama_checked = True
            if ok and models:
                target = self.settings.ollama_model.strip()
                if any(m == target or m.startswith(target + ":") for m in models):
                    self._ollama_ready = True
                    self._ollama_error = ""
                else:
                    self._ollama_ready = False
                    self._ollama_error = (
                        f"Seçili model '{target}' Ollama'da yüklü değil "
                        f"(yüklü modeller: {', '.join(models[:5])})."
                    )
            else:
                self._ollama_ready = False
                self._ollama_error = msg
        return self._ollama_ready, self._ollama_error

    def analyze(
        self,
        job: JobPosting,
        profile: UserProfile,
        *,
        allow_ollama: bool = True,
    ) -> EligibilityAnalysis:
        assert job.id is not None, "Job must be persisted before analysis"
        pre = run_prefilter(job, profile)
        now = utc_now_iso()

        if pre.hard_reject:
            return EligibilityAnalysis(
                job_id=job.id,
                verdict="uygun_degil",
                score=pre.score,
                prefilter_score=pre.score,
                prefilter_notes=pre.notes,
                matched_positions=[],
                summary="Ön eleme kurallarına göre tercihlerinize uygun değil.",
                reasons_for=pre.reasons_for,
                reasons_against=pre.reasons_against,
                required_documents=pre.required_documents,
                osym_codes=pre.osym_codes,
                extracted_deadline=pre.extracted_deadline,
                extracted_kpss=pre.extracted_kpss,
                model_used="prefilter-hard-reject",
                analyzed_at=now,
            )

        if allow_ollama and self.settings.use_ollama:
            ready, err = self.ensure_ollama_ready()
            if ready:
                try:
                    focused = build_focused_excerpt(
                        job, profile, max_chars=self.settings.ollama_max_chars
                    )
                    parsed, raw = self.ollama.analyze_eligibility(
                        self.settings.ollama_model, job, profile, focused
                    )
                    docs = parsed.get("required_documents") or pre.required_documents
                    return EligibilityAnalysis(
                        job_id=job.id,
                        verdict=parsed["verdict"],
                        score=parsed["score"],
                        prefilter_score=pre.score,
                        prefilter_notes=pre.notes,
                        matched_positions=parsed["matched_positions"],
                        summary=parsed["summary"] or "Ollama uygunluk analizi tamamlandı.",
                        reasons_for=parsed["reasons_for"] or pre.reasons_for,
                        reasons_against=parsed["reasons_against"] or pre.reasons_against,
                        required_documents=docs,
                        osym_codes=pre.osym_codes,
                        extracted_deadline=parsed["extracted_deadline"] or pre.extracted_deadline,
                        extracted_kpss=parsed["extracted_kpss"] or pre.extracted_kpss,
                        model_used=f"ollama:{self.settings.ollama_model}",
                        analyzed_at=now,
                        raw_response=raw[:4000],
                    )
                except Exception as exc:
                    pre.notes.append(f"Ollama hatası (ön eleme kullanıldı): {exc}")
            elif err:
                pre.notes.append(err)

        fallback_summary = (
            "Ön eleme tamamlandı (Ollama aktif olduğunda derin yapay zeka incelemesi otomatik güncellenir)."
        )
        return EligibilityAnalysis(
            job_id=job.id,
            verdict=pre.verdict_hint,
            score=pre.score,
            prefilter_score=pre.score,
            prefilter_notes=pre.notes,
            matched_positions=[],
            summary=fallback_summary,
            reasons_for=pre.reasons_for,
            reasons_against=pre.reasons_against,
            required_documents=pre.required_documents,
            osym_codes=pre.osym_codes,
            extracted_deadline=pre.extracted_deadline,
            extracted_kpss=pre.extracted_kpss,
            model_used="prefilter-only",
            analyzed_at=now,
        )

    def ask_question(
        self,
        job: JobPosting,
        profile: UserProfile,
        question: str,
        history: list[dict[str, str]] | None = None,
    ) -> str:
        ready, err = self.ensure_ollama_ready()
        if not ready:
            raise RuntimeError(err or "Ollama erişilebilir değil.")
        focused = build_focused_excerpt(job, profile, max_chars=self.settings.ollama_max_chars)
        return self.ollama.ask_about_job(
            self.settings.ollama_model,
            job,
            profile,
            focused,
            question,
            history=history,
        )
