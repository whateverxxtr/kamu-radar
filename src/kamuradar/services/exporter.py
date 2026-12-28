"""Calendar (.ics) and spreadsheet (.csv) exporters for KamuRadar."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
import io
from pathlib import Path

from kamuradar.core.models import (
    APPLICATION_STAGE_LABELS,
    JOB_CATEGORIES,
    USER_STATUS_LABELS,
    VERDICT_LABELS,
    JobWithAnalysis,
)
from kamuradar.core.text_utils import parse_turkish_date


_CAT_MAP = dict(JOB_CATEGORIES)


def _ics_escape(text: str) -> str:
    return (
        (text or "")
        .replace("\\", "\\\\")
        .replace(";", r"\;")
        .replace(",", r"\,")
        .replace("\r\n", r"\n")
        .replace("\n", r"\n")
    )


def render_jobs_ics(items: list[JobWithAnalysis]) -> str:
    """Render jobs with known deadlines into an RFC 5545 iCalendar string with 3d & 1d alarms."""
    dtstamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//KamuRadar//Turkiye Kamu Ilanlari//TR",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:KamuRadar Son Başvuru Tarihleri",
    ]

    for item in items:
        job = item.job
        ana = item.analysis
        deadline_dt = parse_turkish_date(job.deadline_iso or job.deadline)
        if not deadline_dt:
            continue
        dt_start = deadline_dt.strftime("%Y%m%d")
        dt_end = (deadline_dt + timedelta(days=1)).strftime("%Y%m%d")
        uid = f"kamuradar-{job.source}-{job.id or job.external_id}@kamuradar.local"
        summary = f"Son Başvuru: {job.institution} — {job.title}" if job.institution else f"Son Başvuru: {job.title}"
        desc_parts = [
            f"Kurum: {job.institution or '-'}",
            f"İlan: {job.title}",
            f"Kadro: {_CAT_MAP.get(job.category, job.category)}",
            f"Şehir: {job.city or 'İlan metninde'}",
            f"Link: {job.url}",
        ]
        if ana:
            desc_parts.append(f"Karar: {VERDICT_LABELS.get(ana.verdict, ana.verdict)}")
            if ana.matched_positions:
                desc_parts.append(f"Pozisyon: {', '.join(ana.matched_positions[:3])}")
            if ana.summary:
                desc_parts.append(f"Özet: {ana.summary}")
        if job.user_notes:
            desc_parts.append(f"Notlar: {job.user_notes}")

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{_ics_escape(uid)}",
                f"DTSTAMP:{dtstamp}",
                f"DTSTART;VALUE=DATE:{dt_start}",
                f"DTEND;VALUE=DATE:{dt_end}",
                f"SUMMARY:{_ics_escape(summary[:180])}",
                f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}",
                f"URL:{_ics_escape(job.url)}",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P3D",
                f"DESCRIPTION:{_ics_escape('3 gün kaldı: ' + summary[:100])}",
                "END:VALARM",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:-P1D",
                f"DESCRIPTION:{_ics_escape('Yarın son gün: ' + summary[:100])}",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def export_jobs_to_ics(items: list[JobWithAnalysis], output_path: Path | str) -> int:
    """Write .ics file and return number of events exported."""
    count = sum(1 for it in items if parse_turkish_date(it.job.deadline_iso or it.job.deadline))
    Path(output_path).write_text(render_jobs_ics(items), encoding="utf-8")
    return count


def render_jobs_csv(items: list[JobWithAnalysis]) -> str:
    """Render jobs into UTF-8 CSV text."""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "ID",
            "Karar",
            "Eşleşen Pozisyonlar",
            "Kurum",
            "İlan Başlığı",
            "Kadro Türü",
            "Şehir",
            "Son Başvuru",
            "Durum",
            "Başvuru Aşaması",
            "KPSS",
            "ÖSYM Kodları",
            "Karar Özeti",
            "Kişisel Notlar",
            "Kaynak",
            "Link",
        ]
    )
    for item in items:
        j = item.job
        a = item.analysis
        writer.writerow(
            [
                j.id or "",
                VERDICT_LABELS.get(a.verdict, a.verdict) if a else "Bekliyor",
                " | ".join(a.matched_positions[:4]) if a else "",
                j.institution,
                j.title,
                _CAT_MAP.get(j.category, j.category),
                j.city,
                j.deadline_iso or j.deadline,
                USER_STATUS_LABELS.get(j.user_status, j.user_status),
                APPLICATION_STAGE_LABELS.get(j.application_stage, j.application_stage),
                a.extracted_kpss if a else "",
                " | ".join(a.osym_codes[:5]) if a else "",
                a.summary if a else "",
                j.user_notes,
                j.source,
                j.url,
            ]
        )
    return buf.getvalue()


def export_jobs_to_csv(items: list[JobWithAnalysis], output_path: Path | str) -> int:
    """Write UTF-8-BOM CSV file (LibreOffice Calc / Excel Turkish friendly) and return row count."""
    Path(output_path).write_text(render_jobs_csv(items), encoding="utf-8-sig")
    return len(items)
