"""Matches portal follow-up notices (düzeltme, ek süre, iptal, mülakat, sonuç) to favorited/applied jobs."""

from __future__ import annotations

import re
from typing import Iterable

from kamuradar.core.database import Database
from kamuradar.core.models import FollowupAlert
from kamuradar.core.text_utils import tr_fold


_STOPWORDS = {
    "tc",
    "t.c",
    "ve",
    "ile",
    "icin",
    "ilani",
    "ilan",
    "duyuru",
    "duyurusu",
    "hakkinda",
    "genel",
    "mudurlugu",
    "baskanligi",
    "bakanligi",
    "personel",
    "alimi",
    "alim",
    "sozlesmeli",
    "yili",
    "sinav",
    "sinavi",
    "kadro",
    "basvuru",
    "sonuc",
    "sonuclari",
    "mulakat",
    "sozlu",
    "duzeltme",
    "iptal",
    "ek",
    "sure",
}

_FOLLOWUP_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("iptal", ("iptal", "geri cekil", "kaldiril")),
    ("ek_sure", ("ek sure", "sure uzat", "basvuru suresi uzat", "uzatildi", "uzatilmistir")),
    ("duzeltme", ("duzeltme", "zeyilname", "degisiklik", "revize")),
    ("mulakat", ("sozlu sinav", "mulakat", "uygulamali sinav", "sinav yeri", "sinav takvim")),
    ("evrak", ("evrak teslim", "belge teslim", "istenilen belgeler")),
    ("sonuc", ("sonuclari", "kazanan", "asil", "yedek aday", "yerlestirme sonuc", "nihai basari")),
)


def classify_followup_type(title: str, hint: str = "") -> str:
    """Classify a follow-up notice title into a canonical alert_type."""
    if hint in {"ek_sure", "duzeltme", "iptal", "mulakat", "sonuc", "evrak", "guncelleme"}:
        # Refine generic 'guncelleme' if title gives a clearer signal
        if hint != "guncelleme":
            return hint
    folded = tr_fold(title or "")
    for alert_type, triggers in _FOLLOWUP_PATTERNS:
        if any(t in folded for t in triggers):
            return alert_type
    return hint or "guncelleme"


def is_followup_title(title: str) -> bool:
    """Return True if a posting title clearly looks like an amendment/extension/result/interview notice."""
    folded = tr_fold(title or "")
    for _atype, triggers in _FOLLOWUP_PATTERNS:
        if any(t in folded for t in triggers):
            return True
    return False


def _extract_tokens(text: str) -> set[str]:
    folded = tr_fold(text or "")
    tokens = re.findall(r"[a-z0-9]{3,}", folded)
    return {t for t in tokens if t not in _STOPWORDS and not t.isdigit()}


def _institution_core_tokens(institution: str, title: str) -> set[str]:
    # Institution tokens carry high weight (e.g. "adalet", "saglik", "ankara", "ankara buyuksehir", "tubitak")
    inst_toks = _extract_tokens(institution)
    if inst_toks:
        return inst_toks
    return _extract_tokens(title)


def match_and_record_followups(
    db: Database,
    notices: Iterable[dict[str, str]],
) -> list[FollowupAlert]:
    """Match portal follow-up notices against user's favori / basvuruldu postings and store new alerts."""
    notice_list = [n for n in notices if n and (n.get("title") or "").strip()]
    if not notice_list:
        return []

    tracked_jobs = [
        *db.list_jobs(user_status="favori", active_only=False, limit=300),
        *db.list_jobs(user_status="basvuruldu", active_only=False, limit=300),
    ]
    if not tracked_jobs:
        return []

    # Deduplicate tracked jobs by id
    by_id = {}
    for item in tracked_jobs:
        if item.job.id is not None:
            by_id[item.job.id] = item

    new_alerts: list[FollowupAlert] = []
    for notice in notice_list:
        n_title = (notice.get("title") or "").strip()
        n_url = (notice.get("url") or "").strip()
        n_source = (notice.get("source") or "").strip()
        n_inst = (notice.get("institution") or "").strip()
        alert_type = classify_followup_type(n_title, notice.get("alert_type") or "")

        n_haystack = f"{n_inst} {n_title}".strip()
        n_tokens = _extract_tokens(n_haystack)
        if not n_tokens:
            continue

        for job_id, item in by_id.items():
            job = item.job
            # Do not match a job to its exact own URL
            if n_url and job.url and n_url.rstrip("/") == job.url.rstrip("/"):
                continue

            inst_tokens = _institution_core_tokens(job.institution, job.title)
            title_tokens = _extract_tokens(job.title)

            inst_overlap = inst_tokens & n_tokens
            title_overlap = title_tokens & n_tokens

            # Matching rule:
            # 1) Same portal + institution match (or >=2 meaningful title tokens when portal is single-agency like adalet_pgm/osym)
            # 2) Cross-portal: strong institution match AND at least 1 meaningful role/title keyword match
            same_source = bool(n_source and n_source == job.source)
            matched = False
            if same_source and inst_overlap and (len(inst_overlap) >= 2 or len(title_overlap) >= 1):
                matched = True
            elif same_source and n_source in ("adalet_pgm", "osym", "yok_akademik") and len(title_overlap) >= 2:
                matched = True
            elif inst_overlap and len(inst_overlap) >= 2 and len(title_overlap) >= 1:
                matched = True

            if not matched:
                continue

            alert = db.add_followup_alert(
                job_id=job_id,
                alert_type=alert_type,
                title=n_title,
                url=n_url or job.url,
                source=n_source or job.source,
            )
            if alert is not None:
                alert.job_title = job.title
                alert.job_institution = job.institution
                new_alerts.append(alert)

    return new_alerts
