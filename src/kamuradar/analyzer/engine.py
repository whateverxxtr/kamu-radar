"""Strict binary eligibility engine: Başvurabilirsin (uygun) vs Uygun Değil (uygun_degil) vs Metin Eksik (kontrol_et)."""

from __future__ import annotations

from kamuradar.analyzer.ollama_client import OllamaClient
from kamuradar.analyzer.prefilter import build_focused_excerpt, run_prefilter
from kamuradar.core.database import utc_now_iso
from kamuradar.core.models import (
    CHECK_LABELS,
    AppSettings,
    EligibilityAnalysis,
    JobPosting,
    UserProfile,
)


class EligibilityEngine:
    """Evaluates strict binary eligibility with conjunctive hard gates + Ollama verification."""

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

        # 1. Deterministic hard reject (department/education/KPSS/age/quota/city mismatch)
        if pre.hard_reject:
            summary = pre.blocking_reasons[0] if pre.blocking_reasons else "Şartlarınız ilana uymuyor."
            return EligibilityAnalysis(
                job_id=job.id,
                verdict="uygun_degil",
                score=0,
                prefilter_score=0,
                prefilter_notes=pre.notes,
                matched_positions=[],
                checks=pre.checks,
                summary=summary,
                reasons_for=pre.reasons_for,
                reasons_against=pre.blocking_reasons,
                required_documents=pre.required_documents,
                osym_codes=pre.osym_codes,
                extracted_deadline=pre.extracted_deadline,
                extracted_kpss=pre.extracted_kpss,
                model_used="strict-prefilter",
                analyzed_at=now,
            )

        # 2. Announcement lacks detail text (e.g. RSS title only) -> NEVER pretend it's eligible!
        if pre.insufficient_text:
            return EligibilityAnalysis(
                job_id=job.id,
                verdict="kontrol_et",
                score=0,
                prefilter_score=0,
                prefilter_notes=pre.notes,
                matched_positions=[],
                checks={},
                summary="İlanın detay metni siteden tam çekilemediği için kesin karar verilemedi; resmi bağlantıdan kontrol edin.",
                reasons_for=pre.reasons_for,
                reasons_against=pre.blocking_reasons,
                required_documents=pre.required_documents,
                osym_codes=pre.osym_codes,
                extracted_deadline=pre.extracted_deadline,
                extracted_kpss=pre.extracted_kpss,
                model_used="missing-text",
                analyzed_at=now,
            )

        # 3. Profile not configured yet -> cannot verify eligibility
        if not profile.is_configured():
            return EligibilityAnalysis(
                job_id=job.id,
                verdict="kontrol_et",
                score=0,
                prefilter_score=0,
                prefilter_notes=["Önce Profilim sekmesinden eğitim, bölüm ve KPSS bilgilerinizi doldurun."],
                matched_positions=[],
                checks={},
                summary="Kesin uygunluk kontrolü için önce Profilim sekmesini doldurun.",
                reasons_for=[],
                reasons_against=["Profil bilgileri henüz girilmedi."],
                required_documents=pre.required_documents,
                osym_codes=pre.osym_codes,
                extracted_deadline=pre.extracted_deadline,
                extracted_kpss=pre.extracted_kpss,
                model_used="profile-missing",
                analyzed_at=now,
            )

        # 4. Strict Ollama verification with Python-enforced conjunctive gate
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
                    checks = {**pre.checks, **(parsed.get("checks") or {})}
                    failed_checks = [
                        CHECK_LABELS.get(k, k) for k, ok in checks.items() if not ok
                    ]
                    blocking = list(parsed.get("blocking_reasons") or [])
                    if failed_checks and not blocking:
                        blocking.append(f"Sağlanmayan şartlar: {', '.join(failed_checks)}.")

                    matched_positions = list(parsed.get("matched_positions") or [])
                    # Python hard gate: ALL checks must be True AND at least one position matched AND no blockers
                    strict_eligible = bool(
                        parsed.get("eligible")
                        and not failed_checks
                        and not blocking
                        and len(matched_positions) > 0
                    )

                    if strict_eligible:
                        verdict = "uygun"
                        score = 100
                        summary = parsed.get("summary") or f"Başvurabileceğiniz pozisyon: {', '.join(matched_positions[:2])}."
                    else:
                        verdict = "uygun_degil"
                        score = 0
                        if not blocking:
                            blocking.append("İlanda profilinize birebir uyan bir pozisyon doğrulanamadı.")
                        matched_positions = []
                        summary = parsed.get("summary") or blocking[0]

                    docs = parsed.get("required_documents") or pre.required_documents
                    return EligibilityAnalysis(
                        job_id=job.id,
                        verdict=verdict,
                        score=score,
                        prefilter_score=100,
                        prefilter_notes=pre.notes,
                        matched_positions=matched_positions,
                        evidence_quote=parsed.get("evidence_quote") or "",
                        checks=checks,
                        summary=summary,
                        reasons_for=parsed.get("reasons_for") or pre.reasons_for,
                        reasons_against=blocking,
                        required_documents=docs,
                        osym_codes=pre.osym_codes,
                        extracted_deadline=parsed.get("extracted_deadline") or pre.extracted_deadline,
                        extracted_kpss=parsed.get("extracted_kpss") or pre.extracted_kpss,
                        model_used=f"ollama:{self.settings.ollama_model}",
                        analyzed_at=now,
                        raw_response=raw[:4000],
                    )
                except Exception as exc:
                    pre.notes.append(f"Ollama hatası: {exc}")
            elif err:
                pre.notes.append(err)

        # 5. Ollama offline fallback: ONLY mark uygun if all strict prefilter gates + explicit dept/open-degree passed
        if pre.passed and all(pre.checks.values()) and pre.matched_positions:
            return EligibilityAnalysis(
                job_id=job.id,
                verdict="uygun",
                score=100,
                prefilter_score=100,
                prefilter_notes=[*pre.notes, "Ön eleme tüm şartları doğruladı (Ollama açıldığında detay teyit edilir)."],
                matched_positions=pre.matched_positions,
                checks=pre.checks,
                summary="Ön eleme kurallarına göre şartlarınız tutuyor (Ollama kapalı olduğu için özel şartları ilan metninden teyit edin).",
                reasons_for=pre.reasons_for,
                reasons_against=[],
                required_documents=pre.required_documents,
                osym_codes=pre.osym_codes,
                extracted_deadline=pre.extracted_deadline,
                extracted_kpss=pre.extracted_kpss,
                model_used="prefilter-only",
                analyzed_at=now,
            )

        return EligibilityAnalysis(
            job_id=job.id,
            verdict="uygun_degil",
            score=0,
            prefilter_score=0,
            prefilter_notes=pre.notes,
            matched_positions=[],
            checks=pre.checks,
            summary="Şartlarınız bu ilanla eşleşmedi.",
            reasons_for=pre.reasons_for,
            reasons_against=pre.blocking_reasons or ["Doğrudan eşleşen pozisyon bulunamadı."],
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
