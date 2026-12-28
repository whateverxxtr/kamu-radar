"""Correction & amendment announcement merger (düzeltme / ek süre / zeyilname -> original past/active job)."""

from __future__ import annotations

import re
from typing import Any

from kamuradar.core.database import Database, utc_now_iso
from kamuradar.core.models import JobPosting, JobWithAnalysis
from kamuradar.core.text_utils import (
    clean_whitespace,
    compute_content_hash,
    extract_deadline_hint,
    normalize_deadline_iso,
    parse_turkish_date,
    tr_fold,
)


_CORRECTION_STRONG_TRIGGERS = (
    "duzeltme ilani",
    "ilan duzeltme",
    "duzeltme duyurusu",
    "duzeltme metni",
    "zeyilname",
    "ek sure",
    "sure uzatimi",
    "basvuru suresi uzat",
    "suresi uzatildi",
    "suresi uzatilmistir",
    "ilan tadil",
    "tadil ilani",
    "ilan degisikligi",
    "degisiklik ilani",
    "revize ilan",
    "revize edilmis",
    "guncellenen ilan",
)

_CORRECTION_SOFT_TRIGGERS = (
    "duzeltme",
    "uzatimi",
    "uzatildi",
    "tadil",
)

_RESULT_ONLY_TRIGGERS = (
    "sinav sonuclari",
    "sozlu sinav",
    "mulakat sonuclari",
    "mulakat cagri",
    "yerlestirme sonuc",
    "kazanan aday",
    "asil ve yedek",
    "nihai basari",
    "evrak teslim",
    "kesin kayit",
)

_SINGLE_AGENCY_SOURCES = {
    "adalet_pgm",
    "saglik_yhgm",
    "msb_pertem",
    "tubitak",
    "osym",
    "yok_akademik",
}

_STOPWORDS = {
    "tc",
    "ve",
    "ile",
    "icin",
    "ilani",
    "ilan",
    "ilana",
    "ilanin",
    "duyuru",
    "duyurusu",
    "hakkinda",
    "genel",
    "mudurlugu",
    "mudurlugunden",
    "baskanligi",
    "baskanligindan",
    "bakanligi",
    "bakanligindan",
    "rektorlugu",
    "rektorlugunden",
    "personel",
    "alimi",
    "alim",
    "sozlesmeli",
    "yili",
    "sinav",
    "sinavi",
    "kadro",
    "basvuru",
    "duzeltme",
    "zeyilname",
    "ek",
    "sure",
    "uzatimi",
    "degisiklik",
    "degisikligi",
    "tadil",
    "revize",
    "iliskin",
    "dair",
    "uzere",
    "istihdam",
    "edilmek",
    "alinacaktir",
    "resmi",
    "gazete",
}

_REF_DATE_RE = re.compile(
    r"(\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{1,2}\s+(?:Ocak|Şubat|Mart|Nisan|Mayıs|Haziran|Temmuz|Ağustos|Eylül|Ekim|Kasım|Aralık)\s+\d{4})\s*tarih",
    re.IGNORECASE,
)


def is_correction_announcement(title: str, raw_text: str = "") -> bool:
    """Return True when a posting is a correction/amendment/deadline-extension notice for an earlier ad."""
    t_fold = tr_fold(title or "")
    head_fold = tr_fold((raw_text or "")[:600])

    if any(k in t_fold for k in _CORRECTION_STRONG_TRIGGERS):
        return True

    # Soft trigger in title (e.g. "... Düzeltme") provided it is not a pure exam result announcement
    if any(k in t_fold for k in _CORRECTION_SOFT_TRIGGERS):
        if not any(r in t_fold for r in _RESULT_ONLY_TRIGGERS):
            return True

    # Strong trigger right at the start of body text (e.g. Resmi Gazete PDF whose anchor was just institution name)
    if any(k in head_fold[:260] for k in ("duzeltme ilani", "zeyilname", "basvuru suresi uzat", "ilan duzeltme")):
        return True

    return False


def classify_correction_type(title: str, raw_text: str = "") -> str:
    """Classify correction type as 'ek_sure', 'iptal', or 'duzeltme'."""
    hay = tr_fold(f"{title or ''} {(raw_text or '')[:500]}")
    if any(k in hay for k in ("ek sure", "sure uzat", "uzatildi", "uzatilmistir")):
        return "ek_sure"
    if any(k in hay for k in ("iptal ilani", "iptal edil", "geri cekil")):
        return "iptal"
    return "duzeltme"


def _tokens(text: str) -> set[str]:
    folded = tr_fold(text or "")
    words = re.findall(r"[a-z0-9]{3,}", folded)
    return {w for w in words if w not in _STOPWORDS and not w.isdigit()}


def _extract_referenced_dates(text: str) -> set[str]:
    dates: set[str] = set()
    for m in _REF_DATE_RE.finditer(text or ""):
        dt = parse_turkish_date(m.group(1))
        if dt:
            dates.add(dt.isoformat())
    return dates


def _score_candidate(
    correction: JobPosting,
    candidate: JobPosting,
    *,
    corr_inst_toks: set[str],
    corr_title_toks: set[str],
    corr_all_toks: set[str],
    ref_dates: set[str],
) -> tuple[float, bool]:
    """Return (match_score, has_agency_alignment) between a correction ad and a candidate original ad."""
    cand_inst_toks = _tokens(candidate.institution) or _tokens(candidate.title)
    cand_title_toks = _tokens(candidate.title)
    cand_all_toks = cand_inst_toks | cand_title_toks

    inst_overlap = corr_inst_toks & cand_inst_toks
    cross_inst_overlap = corr_all_toks & cand_inst_toks
    title_overlap = corr_title_toks & cand_title_toks
    all_overlap = corr_all_toks & cand_all_toks

    same_source = bool(correction.source and correction.source == candidate.source)
    single_agency_same = same_source and correction.source in _SINGLE_AGENCY_SOURCES

    agency_aligned = bool(inst_overlap) or bool(cross_inst_overlap) or single_agency_same
    if not agency_aligned and not (ref_dates and candidate.published_at in ref_dates and len(all_overlap) >= 2):
        return 0.0, False

    score = 0.0
    if inst_overlap:
        score += min(70.0, 35.0 * len(inst_overlap))
    elif cross_inst_overlap:
        score += min(50.0, 25.0 * len(cross_inst_overlap))

    if single_agency_same:
        score += 25.0
    elif same_source:
        score += 10.0

    score += min(60.0, 15.0 * len(title_overlap))
    if not title_overlap and all_overlap:
        score += min(24.0, 8.0 * len(all_overlap))

    # Explicit date reference inside the correction text (e.g. "12.12.2026 tarihli ilan")
    if ref_dates and candidate.published_at and candidate.published_at[:10] in ref_dates:
        score += 45.0

    if correction.category and correction.category == candidate.category and correction.category != "diger":
        score += 8.0
    if correction.city and candidate.city and tr_fold(correction.city) == tr_fold(candidate.city):
        score += 10.0

    # Prefer earlier published/seen candidate as the original base ad
    if candidate.published_at and correction.published_at and candidate.published_at <= correction.published_at:
        score += 5.0
    elif candidate.id is not None and correction.id is not None and candidate.id < correction.id:
        score += 5.0

    return score, agency_aligned


def find_original_job_candidates(
    db: Database,
    correction: JobPosting,
    *,
    limit: int = 20,
) -> list[tuple[float, JobWithAnalysis]]:
    """Search ALL jobs in DB (both active AND past/expired) for the best original announcements."""
    all_jobs = db.list_jobs(active_only=False, include_hidden=False, limit=600)
    corr_url = (correction.url or "").rstrip("/")
    corr_inst_toks = _tokens(correction.institution) or _tokens(correction.title)
    corr_title_toks = _tokens(correction.title)
    corr_all_toks = corr_inst_toks | corr_title_toks | _tokens((correction.raw_text or "")[:500])
    ref_dates = _extract_referenced_dates(f"{correction.title}\n{(correction.raw_text or '')[:1500]}")

    scored: list[tuple[float, JobWithAnalysis]] = []
    for item in all_jobs:
        cand = item.job
        if correction.id is not None and cand.id == correction.id:
            continue
        if cand.source == correction.source and cand.external_id == correction.external_id:
            continue
        if corr_url and cand.url and cand.url.rstrip("/") == corr_url:
            continue
        # Avoid chaining correction-onto-correction unless candidate already represents an original base job
        if is_correction_announcement(cand.title) and not (cand.metadata or {}).get("revisions"):
            continue

        score, _aligned = _score_candidate(
            correction,
            cand,
            corr_inst_toks=corr_inst_toks,
            corr_title_toks=corr_title_toks,
            corr_all_toks=corr_all_toks,
            ref_dates=ref_dates,
        )
        if score > 0:
            scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], -(pair[1].job.id or 0)))
    return scored[:limit]


def find_best_original_job(
    db: Database,
    correction: JobPosting,
    *,
    min_score: float = 55.0,
) -> JobWithAnalysis | None:
    """Return the highest-confidence original job (active or past) matching a correction ad."""
    candidates = find_original_job_candidates(db, correction, limit=5)
    if not candidates:
        return None
    best_score, best_item = candidates[0]
    if best_score < min_score:
        return None
    return best_item


def merge_correction_into_job(
    db: Database,
    target_job_id: int,
    correction: JobPosting,
    *,
    delete_source_job_id: int | None = None,
) -> tuple[bool, str]:
    """Idempotently merge a correction/extension announcement into an existing (active or past) job.

    - Appends a clearly demarcated correction section to target.raw_text
    - Unions pdf_urls
    - Updates deadline/deadline_iso when the correction extends or revises the deadline
    - Records structured revision history in target.metadata['revisions']
    - Resets analysis verdict to 'bekliyor' so Ollama re-evaluates the merged full text
    - Records a followup_alert on target_job_id
    - Optionally deletes the standalone duplicate correction job row (preserving user status/notes)
    """
    target_item = db.get_job(target_job_id)
    if not target_item:
        return False, "Hedef ilan veritabanında bulunamadı."
    target = target_item.job

    if delete_source_job_id is not None and delete_source_job_id == target_job_id:
        return False, "Bir ilan kendisiyle birleştirilemez."

    change_type = classify_correction_type(correction.title, correction.raw_text)
    change_label = {
        "ek_sure": "EK SÜRE / SÜRE UZATIMI",
        "iptal": "İPTAL / GERİ ÇEKME",
        "duzeltme": "DÜZELTME / ZEYİLNAME",
    }.get(change_type, "DÜZELTME")

    meta = dict(target.metadata or {})
    revisions: list[dict[str, Any]] = list(meta.get("revisions") or [])
    rev_key = (
        (correction.url or "").rstrip("/")
        or f"{correction.source}:{correction.external_id}"
        or compute_content_hash([correction.title, (correction.raw_text or "")[:500]])
    )

    already_merged = any(str(r.get("key") or "") == rev_key for r in revisions)
    if already_merged:
        if delete_source_job_id is not None:
            db.delete_job(delete_source_job_id)
        return False, "Bu düzeltme ilanı zaten seçili ilanla birleştirilmiş."

    corr_body = clean_whitespace(correction.raw_text or correction.summary or correction.title)
    date_label = correction.published_at or utc_now_iso()[:10]
    section = (
        "\n\n============================================\n"
        f"DÜZELTME / GÜNCELLEME İLANI ({date_label} • {change_label})\n"
        f"Başlık: {correction.title}\n"
        f"Kaynak: {correction.source} | Bağlantı: {correction.url}\n"
        "============================================\n"
        f"{corr_body}"
    )

    base_text = (target.raw_text or target.summary or "").strip()
    merged_text = clean_whitespace(f"{base_text}{section}")
    if len(merged_text) > 60000:
        # Preserve start of original text + full latest correction block
        keep_base = max(4000, 60000 - len(section) - 80)
        merged_text = clean_whitespace(f"{base_text[:keep_base]}\n[...]\n{section}")

    merged_pdfs = list(dict.fromkeys([*(target.pdf_urls or []), *(correction.pdf_urls or [])]))
    if correction.url and ".pdf" in correction.url.lower() and correction.url not in merged_pdfs:
        merged_pdfs.append(correction.url)

    # Smart deadline update (resurrects past/expired ads when deadline is extended!)
    old_dl_iso = target.deadline_iso or ""
    new_dl_raw = correction.deadline or extract_deadline_hint(corr_body)
    new_dl_iso = correction.deadline_iso or normalize_deadline_iso(new_dl_raw)
    final_dl = target.deadline
    final_dl_iso = old_dl_iso
    deadline_updated = False
    if new_dl_iso and (
        not old_dl_iso
        or new_dl_iso > old_dl_iso
        or (change_type == "ek_sure" and new_dl_iso != old_dl_iso)
    ):
        final_dl = new_dl_raw or new_dl_iso
        final_dl_iso = new_dl_iso
        deadline_updated = True

    revisions.append(
        {
            "key": rev_key,
            "type": change_type,
            "title": correction.title[:240],
            "url": correction.url,
            "source": correction.source,
            "published_at": date_label,
            "merged_at": utc_now_iso(),
            "old_deadline": old_dl_iso,
            "new_deadline": final_dl_iso if deadline_updated else "",
        }
    )
    meta["revisions"] = revisions

    # Preserve favorite/applied status and notes if folding an existing DB row
    new_status = target.user_status
    new_notes = target.user_notes
    if delete_source_job_id is not None:
        src_item = db.get_job(delete_source_job_id)
        if src_item:
            priority = {"yeni": 0, "gizli": 0, "favori": 1, "basvuruldu": 2}
            if priority.get(src_item.job.user_status, 0) > priority.get(new_status, 0):
                new_status = src_item.job.user_status
            if src_item.job.user_notes and src_item.job.user_notes not in (new_notes or ""):
                new_notes = (
                    f"{new_notes}\n[Düzeltme notu]: {src_item.job.user_notes}".strip()
                    if new_notes
                    else src_item.job.user_notes
                )

    db.update_job_content(
        target_job_id,
        raw_text=merged_text,
        summary=(target.summary or merged_text[:350]),
        pdf_urls=merged_pdfs,
        deadline=final_dl,
        deadline_iso=final_dl_iso,
        metadata=meta,
        user_status=new_status,
        user_notes=new_notes,
        reset_analysis=True,
    )

    db.add_followup_alert(
        job_id=target_job_id,
        alert_type=change_type,
        title=f"[Birleştirildi] {correction.title}",
        url=correction.url or target.url,
        source=correction.source or target.source,
    )

    if delete_source_job_id is not None:
        db.delete_job(delete_source_job_id)

    dl_msg = f" (Son başvuru güncellendi: {final_dl_iso})" if deadline_updated else ""
    return True, f"'{correction.title[:60]}' düzeltmesi '{target.title[:60]}' ilanıyla birleştirildi{dl_msg}."


def auto_merge_existing_corrections(
    db: Database,
    *,
    min_score: float = 55.0,
) -> list[dict[str, Any]]:
    """Scan existing DB jobs and fold unmerged correction ads into their matching past/active original ads."""
    all_jobs = db.list_jobs(active_only=False, include_hidden=False, limit=600)
    merged_records: list[dict[str, Any]] = []
    processed_ids: set[int] = set()

    for item in all_jobs:
        job = item.job
        if job.id is None or job.id in processed_ids:
            continue
        # Don't merge a base job that already absorbed revisions
        if (job.metadata or {}).get("revisions"):
            continue
        if not is_correction_announcement(job.title, job.raw_text):
            continue

        target_item = find_best_original_job(db, job, min_score=min_score)
        if not target_item or target_item.job.id is None:
            continue
        if target_item.job.id == job.id:
            continue

        ok, msg = merge_correction_into_job(
            db,
            target_item.job.id,
            job,
            delete_source_job_id=job.id,
        )
        if ok:
            processed_ids.add(job.id)
            merged_records.append(
                {
                    "source_id": job.id,
                    "target_id": target_item.job.id,
                    "correction_title": job.title,
                    "target_title": target_item.job.title,
                    "message": msg,
                }
            )

    return merged_records
