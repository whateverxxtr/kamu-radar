"""SQLite persistence layer for KamuRadar."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kamuradar.core.models import (
    AppSettings,
    EligibilityAnalysis,
    JobPosting,
    JobWithAnalysis,
    UserProfile,
)
from kamuradar.core.paths import get_default_db_path
from kamuradar.core.text_utils import compute_content_hash


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS kv_store (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    institution TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'diger',
    city TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    deadline TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT '',
    pdf_urls_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    content_hash TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    user_status TEXT NOT NULL DEFAULT 'yeni',
    notified_at TEXT,
    UNIQUE(source, external_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);
CREATE INDEX IF NOT EXISTS idx_jobs_category ON jobs(category);
CREATE INDEX IF NOT EXISTS idx_jobs_first_seen ON jobs(first_seen_at DESC);

CREATE TABLE IF NOT EXISTS analyses (
    job_id INTEGER PRIMARY KEY,
    verdict TEXT NOT NULL DEFAULT 'bekliyor',
    score INTEGER NOT NULL DEFAULT 0,
    prefilter_score INTEGER NOT NULL DEFAULT 0,
    prefilter_notes_json TEXT NOT NULL DEFAULT '[]',
    matched_positions_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    reasons_for_json TEXT NOT NULL DEFAULT '[]',
    reasons_against_json TEXT NOT NULL DEFAULT '[]',
    extracted_deadline TEXT NOT NULL DEFAULT '',
    extracted_kpss TEXT NOT NULL DEFAULT '',
    model_used TEXT NOT NULL DEFAULT '',
    analyzed_at TEXT NOT NULL DEFAULT '',
    raw_response TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_analyses_verdict_score ON analyses(verdict, score DESC);

CREATE TABLE IF NOT EXISTS scan_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT NOT NULL,
    total_fetched INTEGER NOT NULL DEFAULT 0,
    total_new INTEGER NOT NULL DEFAULT 0,
    analyzed_count INTEGER NOT NULL DEFAULT 0,
    eligible_count INTEGER NOT NULL DEFAULT 0,
    notified_count INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL DEFAULT '{}'
);
"""


class Database:
    """Thread-safe-per-call SQLite repository for KamuRadar."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path else get_default_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(SCHEMA_SQL)

    # --- KV: Profile & Settings ---

    def _get_kv(self, key: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = ?", (key,)
            ).fetchone()
            if not row:
                return None
            try:
                return json.loads(row["value_json"])
            except json.JSONDecodeError:
                return None

    def _set_kv(self, key: str, value: dict[str, Any]) -> None:
        now = utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO kv_store(key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, json.dumps(value, ensure_ascii=False), now),
            )

    def get_profile(self) -> UserProfile:
        return UserProfile.from_dict(self._get_kv("user_profile"))

    def save_profile(self, profile: UserProfile) -> None:
        self._set_kv("user_profile", profile.to_dict())

    def get_settings(self) -> AppSettings:
        return AppSettings.from_dict(self._get_kv("app_settings"))

    def save_settings(self, settings: AppSettings) -> None:
        self._set_kv("app_settings", settings.to_dict())

    # --- Jobs ---

    def upsert_job(self, job: JobPosting) -> tuple[int, bool, bool]:
        """Insert or update a job posting.

        Returns:
            (job_id, is_new, content_changed)
        """
        now = utc_now_iso()
        content_hash = job.content_hash or compute_content_hash(
            [job.title, job.institution, job.deadline, job.raw_text[:20000]]
        )
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, content_hash, raw_text FROM jobs WHERE source = ? AND external_id = ?",
                (job.source, job.external_id),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO jobs(
                        source, external_id, title, institution, url, category, city,
                        published_at, deadline, summary, raw_text, pdf_urls_json,
                        metadata_json, content_hash, first_seen_at, last_seen_at, user_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'yeni')
                    """,
                    (
                        job.source,
                        job.external_id,
                        job.title,
                        job.institution,
                        job.url,
                        job.category,
                        job.city,
                        job.published_at,
                        job.deadline,
                        job.summary,
                        job.raw_text,
                        json.dumps(job.pdf_urls, ensure_ascii=False),
                        json.dumps(job.metadata, ensure_ascii=False),
                        content_hash,
                        now,
                        now,
                    ),
                )
                return int(cur.lastrowid), True, True

            job_id = int(existing["id"])
            old_hash = existing["content_hash"]
            old_raw_len = len(existing["raw_text"] or "")
            new_raw_len = len(job.raw_text or "")
            # Only overwrite raw_text if the new fetch has meaningful text or content actually changed
            best_raw = job.raw_text if new_raw_len >= old_raw_len or old_raw_len == 0 else existing["raw_text"]
            changed = (old_hash != content_hash) and (new_raw_len > 0)
            conn.execute(
                """
                UPDATE jobs SET
                    title = ?,
                    institution = CASE WHEN ? != '' THEN ? ELSE institution END,
                    url = ?,
                    category = ?,
                    city = CASE WHEN ? != '' THEN ? ELSE city END,
                    published_at = CASE WHEN ? != '' THEN ? ELSE published_at END,
                    deadline = CASE WHEN ? != '' THEN ? ELSE deadline END,
                    summary = CASE WHEN ? != '' THEN ? ELSE summary END,
                    raw_text = ?,
                    pdf_urls_json = CASE WHEN ? != '[]' THEN ? ELSE pdf_urls_json END,
                    metadata_json = ?,
                    content_hash = ?,
                    last_seen_at = ?
                WHERE id = ?
                """,
                (
                    job.title,
                    job.institution,
                    job.institution,
                    job.url,
                    job.category,
                    job.city,
                    job.city,
                    job.published_at,
                    job.published_at,
                    job.deadline,
                    job.deadline,
                    job.summary,
                    job.summary,
                    best_raw,
                    json.dumps(job.pdf_urls, ensure_ascii=False),
                    json.dumps(job.pdf_urls, ensure_ascii=False),
                    json.dumps(job.metadata, ensure_ascii=False),
                    content_hash,
                    now,
                    job_id,
                ),
            )
            return job_id, False, changed

    def get_job(self, job_id: int) -> JobWithAnalysis | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT j.*, a.verdict, a.score, a.prefilter_score, a.prefilter_notes_json,
                       a.matched_positions_json, a.summary AS a_summary, a.reasons_for_json,
                       a.reasons_against_json, a.extracted_deadline, a.extracted_kpss,
                       a.model_used, a.analyzed_at, a.raw_response
                FROM jobs j
                LEFT JOIN analyses a ON a.job_id = j.id
                WHERE j.id = ?
                """,
                (job_id,),
            ).fetchone()
            if not row:
                return None
            return self._row_to_job_with_analysis(row)

    def list_jobs(
        self,
        *,
        verdict: str | None = None,
        category: str | None = None,
        source: str | None = None,
        user_status: str | None = None,
        include_hidden: bool = False,
        search: str = "",
        limit: int = 300,
    ) -> list[JobWithAnalysis]:
        clauses: list[str] = []
        params: list[Any] = []

        if not include_hidden and user_status != "gizli":
            clauses.append("j.user_status != 'gizli'")
        if user_status:
            clauses.append("j.user_status = ?")
            params.append(user_status)
        if verdict:
            if verdict == "uygun_ve_kismen":
                clauses.append("a.verdict IN ('uygun', 'kismen_uygun')")
            elif verdict == "bekliyor":
                clauses.append("(a.verdict IS NULL OR a.verdict = 'bekliyor')")
            else:
                clauses.append("a.verdict = ?")
                params.append(verdict)
        if category:
            clauses.append("j.category = ?")
            params.append(category)
        if source:
            clauses.append("j.source = ?")
            params.append(source)
        if search.strip():
            like = f"%{search.strip()}%"
            clauses.append(
                "(j.title LIKE ? OR j.institution LIKE ? OR j.city LIKE ? OR j.raw_text LIKE ? OR COALESCE(a.summary, '') LIKE ?)"
            )
            params.extend([like, like, like, like, like])

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT j.*, a.verdict, a.score, a.prefilter_score, a.prefilter_notes_json,
                   a.matched_positions_json, a.summary AS a_summary, a.reasons_for_json,
                   a.reasons_against_json, a.extracted_deadline, a.extracted_kpss,
                   a.model_used, a.analyzed_at, a.raw_response
            FROM jobs j
            LEFT JOIN analyses a ON a.job_id = j.id
            {where_sql}
            ORDER BY
                CASE a.verdict
                    WHEN 'uygun' THEN 0
                    WHEN 'kismen_uygun' THEN 1
                    WHEN 'belirsiz' THEN 2
                    WHEN 'bekliyor' THEN 3
                    WHEN 'uygun_degil' THEN 4
                    ELSE 3
                END ASC,
                COALESCE(a.score, 0) DESC,
                j.first_seen_at DESC
            LIMIT ?
        """
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_job_with_analysis(r) for r in rows]

    def list_jobs_needing_analysis(self, limit: int = 50, force_all: bool = False) -> list[JobPosting]:
        with self._connect() as conn:
            if force_all:
                rows = conn.execute(
                    "SELECT * FROM jobs WHERE user_status != 'gizli' ORDER BY first_seen_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT j.* FROM jobs j
                    LEFT JOIN analyses a ON a.job_id = j.id
                    WHERE j.user_status != 'gizli'
                      AND (a.job_id IS NULL OR a.verdict = 'bekliyor' OR a.model_used = 'prefilter-only')
                    ORDER BY j.first_seen_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
            return [self._row_to_job(r) for r in rows]

    def save_analysis(self, analysis: EligibilityAnalysis) -> None:
        now = analysis.analyzed_at or utc_now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO analyses(
                    job_id, verdict, score, prefilter_score, prefilter_notes_json,
                    matched_positions_json, summary, reasons_for_json, reasons_against_json,
                    extracted_deadline, extracted_kpss, model_used, analyzed_at, raw_response
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    verdict = excluded.verdict,
                    score = excluded.score,
                    prefilter_score = excluded.prefilter_score,
                    prefilter_notes_json = excluded.prefilter_notes_json,
                    matched_positions_json = excluded.matched_positions_json,
                    summary = excluded.summary,
                    reasons_for_json = excluded.reasons_for_json,
                    reasons_against_json = excluded.reasons_against_json,
                    extracted_deadline = excluded.extracted_deadline,
                    extracted_kpss = excluded.extracted_kpss,
                    model_used = excluded.model_used,
                    analyzed_at = excluded.analyzed_at,
                    raw_response = excluded.raw_response
                """,
                (
                    analysis.job_id,
                    analysis.verdict,
                    int(analysis.score),
                    int(analysis.prefilter_score),
                    json.dumps(analysis.prefilter_notes, ensure_ascii=False),
                    json.dumps(analysis.matched_positions, ensure_ascii=False),
                    analysis.summary,
                    json.dumps(analysis.reasons_for, ensure_ascii=False),
                    json.dumps(analysis.reasons_against, ensure_ascii=False),
                    analysis.extracted_deadline,
                    analysis.extracted_kpss,
                    analysis.model_used,
                    now,
                    analysis.raw_response,
                ),
            )
            if analysis.extracted_deadline:
                conn.execute(
                    "UPDATE jobs SET deadline = CASE WHEN deadline = '' THEN ? ELSE deadline END WHERE id = ?",
                    (analysis.extracted_deadline, analysis.job_id),
                )

    def clear_analyses(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM analyses")

    def set_job_status(self, job_id: int, status: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET user_status = ? WHERE id = ?", (status, job_id))

    def mark_notified(self, job_ids: list[int]) -> None:
        if not job_ids:
            return
        now = utc_now_iso()
        with self._connect() as conn:
            conn.executemany(
                "UPDATE jobs SET notified_at = ? WHERE id = ?",
                [(now, jid) for jid in job_ids],
            )

    def get_unnotified_eligible_jobs(
        self, verdicts: list[str], min_score: int
    ) -> list[JobWithAnalysis]:
        if not verdicts:
            return []
        placeholders = ",".join("?" for _ in verdicts)
        sql = f"""
            SELECT j.*, a.verdict, a.score, a.prefilter_score, a.prefilter_notes_json,
                   a.matched_positions_json, a.summary AS a_summary, a.reasons_for_json,
                   a.reasons_against_json, a.extracted_deadline, a.extracted_kpss,
                   a.model_used, a.analyzed_at, a.raw_response
            FROM jobs j
            INNER JOIN analyses a ON a.job_id = j.id
            WHERE j.notified_at IS NULL
              AND j.user_status != 'gizli'
              AND a.verdict IN ({placeholders})
              AND a.score >= ?
            ORDER BY a.score DESC, j.first_seen_at DESC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, [*verdicts, int(min_score)]).fetchall()
            return [self._row_to_job_with_analysis(r) for r in rows]

    def get_stats(self) -> dict[str, int]:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM jobs WHERE user_status != 'gizli'").fetchone()[0]
            uygun = conn.execute(
                """
                SELECT COUNT(*) FROM jobs j
                JOIN analyses a ON a.job_id = j.id
                WHERE j.user_status != 'gizli' AND a.verdict = 'uygun'
                """
            ).fetchone()[0]
            kismen = conn.execute(
                """
                SELECT COUNT(*) FROM jobs j
                JOIN analyses a ON a.job_id = j.id
                WHERE j.user_status != 'gizli' AND a.verdict = 'kismen_uygun'
                """
            ).fetchone()[0]
            yeni = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE user_status = 'yeni'"
            ).fetchone()[0]
            favori = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE user_status = 'favori'"
            ).fetchone()[0]
            basvuruldu = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE user_status = 'basvuruldu'"
            ).fetchone()[0]
            return {
                "total": int(total),
                "uygun": int(uygun),
                "kismen_uygun": int(kismen),
                "yeni": int(yeni),
                "favori": int(favori),
                "basvuruldu": int(basvuruldu),
            }

    def record_scan_log(
        self,
        *,
        started_at: str,
        finished_at: str,
        total_fetched: int,
        total_new: int,
        analyzed_count: int,
        eligible_count: int,
        notified_count: int,
        details: dict[str, Any],
    ) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO scan_logs(
                    started_at, finished_at, total_fetched, total_new,
                    analyzed_count, eligible_count, notified_count, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    started_at,
                    finished_at,
                    total_fetched,
                    total_new,
                    analyzed_count,
                    eligible_count,
                    notified_count,
                    json.dumps(details, ensure_ascii=False),
                ),
            )

    def get_last_scan_log(self) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM scan_logs ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return {
                "started_at": row["started_at"],
                "finished_at": row["finished_at"],
                "total_fetched": row["total_fetched"],
                "total_new": row["total_new"],
                "analyzed_count": row["analyzed_count"],
                "eligible_count": row["eligible_count"],
                "notified_count": row["notified_count"],
                "details": json.loads(row["details_json"] or "{}"),
            }

    @staticmethod
    def _row_to_job(row: sqlite3.Row) -> JobPosting:
        return JobPosting(
            id=int(row["id"]),
            source=row["source"],
            external_id=row["external_id"],
            title=row["title"],
            institution=row["institution"],
            url=row["url"],
            category=row["category"],
            city=row["city"],
            published_at=row["published_at"],
            deadline=row["deadline"],
            summary=row["summary"],
            raw_text=row["raw_text"],
            pdf_urls=json.loads(row["pdf_urls_json"] or "[]"),
            metadata=json.loads(row["metadata_json"] or "{}"),
            content_hash=row["content_hash"],
            first_seen_at=row["first_seen_at"],
            user_status=row["user_status"],
            notified_at=row["notified_at"],
        )

    @classmethod
    def _row_to_job_with_analysis(cls, row: sqlite3.Row) -> JobWithAnalysis:
        job = cls._row_to_job(row)
        analysis = None
        if row["verdict"] is not None:
            analysis = EligibilityAnalysis(
                job_id=int(row["id"]),
                verdict=row["verdict"],
                score=int(row["score"] or 0),
                prefilter_score=int(row["prefilter_score"] or 0),
                prefilter_notes=json.loads(row["prefilter_notes_json"] or "[]"),
                matched_positions=json.loads(row["matched_positions_json"] or "[]"),
                summary=row["a_summary"] or "",
                reasons_for=json.loads(row["reasons_for_json"] or "[]"),
                reasons_against=json.loads(row["reasons_against_json"] or "[]"),
                extracted_deadline=row["extracted_deadline"] or "",
                extracted_kpss=row["extracted_kpss"] or "",
                model_used=row["model_used"] or "",
                analyzed_at=row["analyzed_at"] or "",
                raw_response=row["raw_response"] or "",
            )
        return JobWithAnalysis(job=job, analysis=analysis)
