"""SQLite persistence layer for KamuRadar (with automatic non-destructive schema migration)."""

from __future__ import annotations

from datetime import date, datetime, timezone
import json
import sqlite3
from pathlib import Path
from typing import Any
import uuid

from kamuradar.core.models import (
    AppSettings,
    EligibilityAnalysis,
    FollowupAlert,
    JobPosting,
    JobWithAnalysis,
    UserProfile,
)
from kamuradar.core.paths import get_default_db_path
from kamuradar.core.text_utils import (
    compute_content_hash,
    days_until_deadline,
    normalize_deadline_iso,
)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


_ANALYSIS_SELECT_COLS = """
    a.verdict, a.score, a.prefilter_score, a.prefilter_notes_json,
    a.matched_positions_json, a.summary AS a_summary, a.reasons_for_json,
    a.reasons_against_json, a.required_documents_json, a.osym_codes_json,
    a.checks_json, a.evidence_quote,
    a.extracted_deadline, a.extracted_kpss,
    a.interview_status, a.quota_count, a.application_channel, a.salary_or_contract,
    a.model_used, a.analyzed_at, a.raw_response
"""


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
    application_start TEXT NOT NULL DEFAULT '',
    deadline TEXT NOT NULL DEFAULT '',
    deadline_iso TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    raw_text TEXT NOT NULL DEFAULT '',
    pdf_urls_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    content_hash TEXT NOT NULL DEFAULT '',
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    user_status TEXT NOT NULL DEFAULT 'yeni',
    application_stage TEXT NOT NULL DEFAULT 'hazirlik',
    user_notes TEXT NOT NULL DEFAULT '',
    checklist_json TEXT NOT NULL DEFAULT '[]',
    notified_at TEXT,
    deadline_reminded_json TEXT NOT NULL DEFAULT '[]',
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
    required_documents_json TEXT NOT NULL DEFAULT '[]',
    osym_codes_json TEXT NOT NULL DEFAULT '[]',
    checks_json TEXT NOT NULL DEFAULT '{}',
    evidence_quote TEXT NOT NULL DEFAULT '',
    extracted_deadline TEXT NOT NULL DEFAULT '',
    extracted_kpss TEXT NOT NULL DEFAULT '',
    interview_status TEXT NOT NULL DEFAULT '',
    quota_count TEXT NOT NULL DEFAULT '',
    application_channel TEXT NOT NULL DEFAULT '',
    salary_or_contract TEXT NOT NULL DEFAULT '',
    model_used TEXT NOT NULL DEFAULT '',
    analyzed_at TEXT NOT NULL DEFAULT '',
    raw_response TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_analyses_verdict_score ON analyses(verdict, score DESC);

CREATE TABLE IF NOT EXISTS followup_alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL,
    alert_type TEXT NOT NULL DEFAULT 'guncelleme',
    title TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    detected_at TEXT NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0,
    notified_at TEXT,
    UNIQUE(job_id, url),
    FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_followup_alerts_job ON followup_alerts(job_id);
CREATE INDEX IF NOT EXISTS idx_followup_alerts_seen ON followup_alerts(seen);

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

_JOB_MIGRATIONS = (
    ("application_start", "TEXT NOT NULL DEFAULT ''"),
    ("deadline_iso", "TEXT NOT NULL DEFAULT ''"),
    ("application_stage", "TEXT NOT NULL DEFAULT 'hazirlik'"),
    ("user_notes", "TEXT NOT NULL DEFAULT ''"),
    ("checklist_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("deadline_reminded_json", "TEXT NOT NULL DEFAULT '[]'"),
)

_ANALYSIS_MIGRATIONS = (
    ("required_documents_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("osym_codes_json", "TEXT NOT NULL DEFAULT '[]'"),
    ("checks_json", "TEXT NOT NULL DEFAULT '{}'"),
    ("evidence_quote", "TEXT NOT NULL DEFAULT ''"),
    ("interview_status", "TEXT NOT NULL DEFAULT ''"),
    ("quota_count", "TEXT NOT NULL DEFAULT ''"),
    ("application_channel", "TEXT NOT NULL DEFAULT ''"),
    ("salary_or_contract", "TEXT NOT NULL DEFAULT ''"),
)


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
            self._apply_migrations(conn)

    def _apply_migrations(self, conn: sqlite3.Connection) -> None:
        job_cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        for col, col_def in _JOB_MIGRATIONS:
            if col not in job_cols:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {col_def}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_deadline_iso ON jobs(deadline_iso)")

        ana_cols = {row["name"] for row in conn.execute("PRAGMA table_info(analyses)").fetchall()}
        for col, col_def in _ANALYSIS_MIGRATIONS:
            if col not in ana_cols:
                conn.execute(f"ALTER TABLE analyses ADD COLUMN {col} {col_def}")

        # Convert any legacy fuzzy v0.1/v0.2 verdicts ('kismen_uygun', 'belirsiz') to re-analyze cleanly
        conn.execute(
            "UPDATE analyses SET verdict = 'bekliyor', model_used = 'prefilter-only' "
            "WHERE verdict IN ('kismen_uygun', 'belirsiz')"
        )

        # Backfill deadline_iso for any previously saved rows that only had raw deadline text
        rows = conn.execute(
            "SELECT id, deadline, published_at FROM jobs WHERE deadline != '' AND deadline_iso = ''"
        ).fetchall()
        for row in rows:
            ref = None
            if row["published_at"]:
                try:
                    ref = date.fromisoformat(row["published_at"][:10])
                except ValueError:
                    ref = None
            iso = normalize_deadline_iso(row["deadline"], reference_date=ref)
            if iso:
                conn.execute("UPDATE jobs SET deadline_iso = ? WHERE id = ?", (iso, row["id"]))

        # One-time v0.4.2 cleanup: remove old broken SBB rows that lacked PDF text (preserving favorites/applied)
        # and queue old prefilter-only rows for fresh Ollama verification.
        mig_row = conn.execute(
            "SELECT 1 FROM kv_store WHERE key = 'migration_v042_sbb_and_ollama'"
        ).fetchone()
        if mig_row is None:
            conn.execute(
                """
                DELETE FROM jobs
                WHERE source = 'sbb_kamuilan'
                  AND user_status = 'yeni'
                  AND length(COALESCE(raw_text, '')) < 220
                """
            )
            conn.execute(
                "DELETE FROM analyses WHERE job_id NOT IN (SELECT id FROM jobs)"
            )
            conn.execute(
                "UPDATE analyses SET verdict = 'bekliyor' WHERE model_used = 'prefilter-only'"
            )
            conn.execute(
                "INSERT OR REPLACE INTO kv_store(key, value_json, updated_at) VALUES (?, ?, ?)",
                ("migration_v042_sbb_and_ollama", '{"done": true}', utc_now_iso()),
            )

        # One-time v0.5.0 migration: enable the 2 newly added official portals for existing users
        mig_v050 = conn.execute(
            "SELECT 1 FROM kv_store WHERE key = 'migration_v050_new_sources'"
        ).fetchone()
        if mig_v050 is None:
            settings_row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = 'app_settings'"
            ).fetchone()
            if settings_row:
                try:
                    sdata = json.loads(settings_row["value_json"])
                    sources = list(sdata.get("enabled_sources") or [])
                    changed = False
                    for new_src in ("yerel_yonetimler", "adalet_pgm"):
                        if new_src not in sources:
                            sources.append(new_src)
                            changed = True
                    if changed:
                        sdata["enabled_sources"] = sources
                        conn.execute(
                            "UPDATE kv_store SET value_json = ?, updated_at = ? WHERE key = 'app_settings'",
                            (json.dumps(sdata, ensure_ascii=False), utc_now_iso()),
                        )
                except Exception:
                    pass
            conn.execute(
                "INSERT OR REPLACE INTO kv_store(key, value_json, updated_at) VALUES (?, ?, ?)",
                ("migration_v050_new_sources", '{"done": true}', utc_now_iso()),
            )

        # One-time v0.6.0 migration: enable the 3 newly added official portals (12 total)
        mig_v060 = conn.execute(
            "SELECT 1 FROM kv_store WHERE key = 'migration_v060_new_sources'"
        ).fetchone()
        if mig_v060 is None:
            settings_row = conn.execute(
                "SELECT value_json FROM kv_store WHERE key = 'app_settings'"
            ).fetchone()
            if settings_row:
                try:
                    sdata = json.loads(settings_row["value_json"])
                    sources = list(sdata.get("enabled_sources") or [])
                    changed = False
                    for new_src in ("tubitak", "saglik_yhgm", "msb_pertem"):
                        if new_src not in sources:
                            sources.append(new_src)
                            changed = True
                    if changed:
                        sdata["enabled_sources"] = sources
                        conn.execute(
                            "UPDATE kv_store SET value_json = ?, updated_at = ? WHERE key = 'app_settings'",
                            (json.dumps(sdata, ensure_ascii=False), utc_now_iso()),
                        )
                except Exception:
                    pass
            conn.execute(
                "INSERT OR REPLACE INTO kv_store(key, value_json, updated_at) VALUES (?, ?, ?)",
                ("migration_v060_new_sources", '{"done": true}', utc_now_iso()),
            )

    # --- KV: Profile(s) & Settings ---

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

    def _ensure_profiles_store(self) -> dict[str, Any]:
        store = self._get_kv("profiles_store")
        if isinstance(store, dict) and isinstance(store.get("profiles"), dict) and store["profiles"]:
            active_id = store.get("active_id")
            if active_id not in store["profiles"]:
                store["active_id"] = next(iter(store["profiles"]))
                self._set_kv("profiles_store", store)
            return store

        current = UserProfile.from_dict(self._get_kv("user_profile"))
        default_name = current.full_name.strip() or "Ana Profil"
        store = {
            "active_id": "default",
            "profiles": {
                "default": {
                    "name": default_name,
                    "profile": current.to_dict(),
                }
            },
        }
        self._set_kv("profiles_store", store)
        return store

    def list_profiles(self) -> list[dict[str, Any]]:
        store = self._ensure_profiles_store()
        active_id = store["active_id"]
        result: list[dict[str, Any]] = []
        for pid, entry in store["profiles"].items():
            if not isinstance(entry, dict):
                continue
            result.append(
                {
                    "id": pid,
                    "name": str(entry.get("name") or pid),
                    "active": pid == active_id,
                }
            )
        return result

    def get_active_profile_id(self) -> str:
        return str(self._ensure_profiles_store()["active_id"])

    def get_profile(self) -> UserProfile:
        return UserProfile.from_dict(self._get_kv("user_profile"))

    def save_profile(self, profile: UserProfile) -> None:
        data = profile.to_dict()
        self._set_kv("user_profile", data)
        store = self._ensure_profiles_store()
        active_id = store["active_id"]
        entry = store["profiles"].get(active_id) or {"name": "Ana Profil"}
        entry["profile"] = data
        store["profiles"][active_id] = entry
        self._set_kv("profiles_store", store)

    def switch_profile(self, profile_id: str) -> UserProfile:
        store = self._ensure_profiles_store()
        if profile_id not in store["profiles"]:
            return self.get_profile()
        store["active_id"] = profile_id
        self._set_kv("profiles_store", store)
        prof = UserProfile.from_dict(store["profiles"][profile_id].get("profile"))
        self._set_kv("user_profile", prof.to_dict())
        return prof

    def create_profile(
        self,
        name: str,
        profile: UserProfile | None = None,
        *,
        activate: bool = True,
    ) -> tuple[str, UserProfile]:
        store = self._ensure_profiles_store()
        clean_name = (name or "").strip() or f"Profil {len(store['profiles']) + 1}"
        pid = f"p_{uuid.uuid4().hex[:8]}"
        prof = profile or UserProfile()
        store["profiles"][pid] = {
            "name": clean_name,
            "profile": prof.to_dict(),
        }
        if activate:
            store["active_id"] = pid
            self._set_kv("user_profile", prof.to_dict())
        self._set_kv("profiles_store", store)
        return pid, prof

    def rename_profile(self, profile_id: str, new_name: str) -> bool:
        clean = (new_name or "").strip()
        if not clean:
            return False
        store = self._ensure_profiles_store()
        if profile_id not in store["profiles"]:
            return False
        store["profiles"][profile_id]["name"] = clean
        self._set_kv("profiles_store", store)
        return True

    def delete_profile(self, profile_id: str) -> bool:
        store = self._ensure_profiles_store()
        if profile_id not in store["profiles"] or len(store["profiles"]) <= 1:
            return False
        del store["profiles"][profile_id]
        if store["active_id"] == profile_id:
            new_active = next(iter(store["profiles"]))
            store["active_id"] = new_active
            prof = UserProfile.from_dict(store["profiles"][new_active].get("profile"))
            self._set_kv("user_profile", prof.to_dict())
        self._set_kv("profiles_store", store)
        return True

    def get_settings(self) -> AppSettings:
        return AppSettings.from_dict(self._get_kv("app_settings"))

    def save_settings(self, settings: AppSettings) -> None:
        self._set_kv("app_settings", settings.to_dict())

    # --- Jobs ---

    def upsert_job(self, job: JobPosting) -> tuple[int, bool, bool]:
        """Insert or update a job posting. Returns (job_id, is_new, content_changed)."""
        now = utc_now_iso()
        ref_date = None
        if job.published_at:
            try:
                ref_date = date.fromisoformat(job.published_at[:10])
            except ValueError:
                ref_date = None
        deadline_iso = job.deadline_iso or normalize_deadline_iso(job.deadline, reference_date=ref_date)
        content_hash = job.content_hash or compute_content_hash(
            [job.title, job.institution, job.deadline, job.raw_text[:20000]]
        )

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, content_hash, raw_text, metadata_json, pdf_urls_json, deadline, deadline_iso "
                "FROM jobs WHERE source = ? AND external_id = ?",
                (job.source, job.external_id),
            ).fetchone()

            if existing is None:
                cur = conn.execute(
                    """
                    INSERT INTO jobs(
                        source, external_id, title, institution, url, category, city,
                        published_at, application_start, deadline, deadline_iso,
                        summary, raw_text, pdf_urls_json, metadata_json, content_hash,
                        first_seen_at, last_seen_at, user_status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'yeni')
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
                        job.application_start,
                        job.deadline,
                        deadline_iso,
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
            old_raw = existing["raw_text"] or ""
            old_raw_len = len(old_raw)
            new_raw = job.raw_text or ""
            new_raw_len = len(new_raw)

            try:
                old_meta = json.loads(existing["metadata_json"] or "{}")
                if not isinstance(old_meta, dict):
                    old_meta = {}
            except Exception:
                old_meta = {}
            merged_meta = {**old_meta, **(job.metadata or {})}
            if old_meta.get("revisions"):
                merged_meta["revisions"] = old_meta["revisions"]

            try:
                old_pdfs = json.loads(existing["pdf_urls_json"] or "[]")
                if not isinstance(old_pdfs, list):
                    old_pdfs = []
            except Exception:
                old_pdfs = []
            merged_pdfs = list(dict.fromkeys([*old_pdfs, *(job.pdf_urls or [])]))

            # Never overwrite an announcement that already has merged correction blocks
            has_merged_revisions = bool(old_meta.get("revisions")) or (
                "DÜZELTME / GÜNCELLEME İLANI" in old_raw
            )
            if has_merged_revisions:
                best_raw = old_raw
            else:
                best_raw = new_raw if new_raw_len >= old_raw_len or old_raw_len == 0 else old_raw

            # Never regress a later extended deadline saved by a merged correction
            old_dl_iso = existing["deadline_iso"] or ""
            effective_dl = job.deadline
            effective_dl_iso = deadline_iso
            if has_merged_revisions and old_dl_iso and (not deadline_iso or old_dl_iso > deadline_iso):
                effective_dl = existing["deadline"] or job.deadline
                effective_dl_iso = old_dl_iso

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
                    application_start = CASE WHEN ? != '' THEN ? ELSE application_start END,
                    deadline = CASE WHEN ? != '' THEN ? ELSE deadline END,
                    deadline_iso = CASE WHEN ? != '' THEN ? ELSE deadline_iso END,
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
                    job.application_start,
                    job.application_start,
                    effective_dl,
                    effective_dl,
                    effective_dl_iso,
                    effective_dl_iso,
                    job.summary,
                    job.summary,
                    best_raw,
                    json.dumps(merged_pdfs, ensure_ascii=False),
                    json.dumps(merged_pdfs, ensure_ascii=False),
                    json.dumps(merged_meta, ensure_ascii=False),
                    content_hash,
                    now,
                    job_id,
                ),
            )
            if old_raw_len < 220 and len(best_raw or "") >= 220:
                conn.execute(
                    "UPDATE analyses SET verdict = 'bekliyor' WHERE job_id = ? AND verdict = 'kontrol_et'",
                    (job_id,),
                )
            return job_id, False, changed

    def update_job_content(
        self,
        job_id: int,
        *,
        raw_text: str | None = None,
        summary: str | None = None,
        pdf_urls: list[str] | None = None,
        deadline: str | None = None,
        deadline_iso: str | None = None,
        metadata: dict[str, Any] | None = None,
        user_status: str | None = None,
        user_notes: str | None = None,
        reset_analysis: bool = True,
    ) -> bool:
        """Update job text/PDFs/deadline/metadata in-place (used by OCR refetch & correction merge)."""
        now = utc_now_iso()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
            if not row:
                return False

            new_raw = row["raw_text"] if raw_text is None else raw_text
            new_summary = row["summary"] if summary is None else summary
            new_pdfs = (
                row["pdf_urls_json"]
                if pdf_urls is None
                else json.dumps(list(dict.fromkeys(pdf_urls)), ensure_ascii=False)
            )
            new_dl = row["deadline"] if deadline is None else deadline
            new_dl_iso = row["deadline_iso"] if deadline_iso is None else deadline_iso
            new_meta = (
                row["metadata_json"]
                if metadata is None
                else json.dumps(metadata, ensure_ascii=False)
            )
            new_status = row["user_status"] if user_status is None else user_status
            new_notes = row["user_notes"] if user_notes is None else user_notes
            new_hash = compute_content_hash([row["title"], new_dl_iso or new_dl, (new_raw or "")[:4000]])

            conn.execute(
                """
                UPDATE jobs SET
                    raw_text = ?,
                    summary = ?,
                    pdf_urls_json = ?,
                    deadline = ?,
                    deadline_iso = ?,
                    metadata_json = ?,
                    user_status = ?,
                    user_notes = ?,
                    content_hash = ?,
                    last_seen_at = ?
                WHERE id = ?
                """,
                (
                    new_raw,
                    new_summary,
                    new_pdfs,
                    new_dl,
                    new_dl_iso,
                    new_meta,
                    new_status,
                    new_notes,
                    new_hash,
                    now,
                    job_id,
                ),
            )
            if reset_analysis:
                conn.execute(
                    "UPDATE analyses SET verdict = 'bekliyor' WHERE job_id = ?",
                    (job_id,),
                )
            return True

    def delete_job(self, job_id: int) -> bool:
        """Delete a job row (e.g. a standalone correction announcement after folding into its original job)."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cur.rowcount > 0

    def get_job(self, job_id: int) -> JobWithAnalysis | None:
        with self._connect() as conn:
            row = conn.execute(
                f"""
                SELECT j.*, {_ANALYSIS_SELECT_COLS}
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
        active_only: bool = True,
        today: date | None = None,
        search: str = "",
        limit: int = 300,
    ) -> list[JobWithAnalysis]:
        clauses: list[str] = []
        params: list[Any] = []
        today_iso = (today or date.today()).isoformat()

        if not include_hidden and user_status != "gizli":
            clauses.append("j.user_status != 'gizli'")
        if user_status:
            clauses.append("j.user_status = ?")
            params.append(user_status)
        if active_only and user_status not in ("basvuruldu", "gizli"):
            clauses.append("(j.deadline_iso = '' OR j.deadline_iso >= ?)")
            params.append(today_iso)
        if verdict:
            if verdict in ("uygun", "uygun_ve_kismen"):
                clauses.append("a.verdict = 'uygun'")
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
            SELECT j.*, {_ANALYSIS_SELECT_COLS}
            FROM jobs j
            LEFT JOIN analyses a ON a.job_id = j.id
            {where_sql}
            ORDER BY
                CASE a.verdict
                    WHEN 'uygun' THEN 0
                    WHEN 'kontrol_et' THEN 1
                    WHEN 'bekliyor' THEN 2
                    WHEN 'uygun_degil' THEN 3
                    ELSE 2
                END ASC,
                CASE WHEN j.deadline_iso = '' THEN '9999-12-31' ELSE j.deadline_iso END ASC,
                j.first_seen_at DESC
            LIMIT ?
        """
        params.append(limit)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [self._row_to_job_with_analysis(r) for r in rows]

    def list_jobs_needing_analysis(
        self,
        limit: int = 50,
        force_all: bool = False,
        active_only: bool = True,
        today: date | None = None,
    ) -> list[JobPosting]:
        today_iso = (today or date.today()).isoformat()
        active_clause = "AND (j.deadline_iso = '' OR j.deadline_iso >= ?)" if active_only else ""
        params: list[Any] = [today_iso, limit] if active_only else [limit]

        with self._connect() as conn:
            if force_all:
                rows = conn.execute(
                    f"""
                    SELECT j.* FROM jobs j
                    WHERE j.user_status != 'gizli' {active_clause}
                    ORDER BY j.first_seen_at DESC LIMIT ?
                    """,
                    params,
                ).fetchall()
            else:
                rows = conn.execute(
                    f"""
                    SELECT j.* FROM jobs j
                    LEFT JOIN analyses a ON a.job_id = j.id
                    WHERE j.user_status != 'gizli'
                      {active_clause}
                      AND (a.job_id IS NULL OR a.verdict = 'bekliyor' OR a.model_used = 'prefilter-only')
                    ORDER BY j.first_seen_at DESC
                    LIMIT ?
                    """,
                    params,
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
                    required_documents_json, osym_codes_json, checks_json, evidence_quote,
                    extracted_deadline, extracted_kpss,
                    interview_status, quota_count, application_channel, salary_or_contract,
                    model_used, analyzed_at, raw_response
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    verdict = excluded.verdict,
                    score = excluded.score,
                    prefilter_score = excluded.prefilter_score,
                    prefilter_notes_json = excluded.prefilter_notes_json,
                    matched_positions_json = excluded.matched_positions_json,
                    summary = excluded.summary,
                    reasons_for_json = excluded.reasons_for_json,
                    reasons_against_json = excluded.reasons_against_json,
                    required_documents_json = excluded.required_documents_json,
                    osym_codes_json = excluded.osym_codes_json,
                    checks_json = excluded.checks_json,
                    evidence_quote = excluded.evidence_quote,
                    extracted_deadline = excluded.extracted_deadline,
                    extracted_kpss = excluded.extracted_kpss,
                    interview_status = excluded.interview_status,
                    quota_count = excluded.quota_count,
                    application_channel = excluded.application_channel,
                    salary_or_contract = excluded.salary_or_contract,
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
                    json.dumps(analysis.required_documents, ensure_ascii=False),
                    json.dumps(analysis.osym_codes, ensure_ascii=False),
                    json.dumps(analysis.checks, ensure_ascii=False),
                    analysis.evidence_quote,
                    analysis.extracted_deadline,
                    analysis.extracted_kpss,
                    analysis.interview_status,
                    analysis.quota_count,
                    analysis.application_channel,
                    analysis.salary_or_contract,
                    analysis.model_used,
                    now,
                    analysis.raw_response,
                ),
            )
            if analysis.extracted_deadline:
                iso = normalize_deadline_iso(analysis.extracted_deadline)
                conn.execute(
                    """
                    UPDATE jobs SET
                        deadline = CASE WHEN deadline = '' THEN ? ELSE deadline END,
                        deadline_iso = CASE WHEN deadline_iso = '' AND ? != '' THEN ? ELSE deadline_iso END
                    WHERE id = ?
                    """,
                    (analysis.extracted_deadline, iso, iso, analysis.job_id),
                )

            if analysis.required_documents:
                row = conn.execute(
                    "SELECT checklist_json FROM jobs WHERE id = ?", (analysis.job_id,)
                ).fetchone()
                if row and row["checklist_json"] in ("", "[]"):
                    seeded = [{"text": doc, "done": False} for doc in analysis.required_documents]
                    conn.execute(
                        "UPDATE jobs SET checklist_json = ? WHERE id = ?",
                        (json.dumps(seeded, ensure_ascii=False), analysis.job_id),
                    )

    def set_job_status(self, job_id: int, status: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE jobs SET user_status = ? WHERE id = ?", (status, job_id))
            if status == "basvuruldu":
                conn.execute(
                    "UPDATE jobs SET application_stage = CASE WHEN application_stage = 'hazirlik' THEN 'basvuruldu' ELSE application_stage END WHERE id = ?",
                    (job_id,),
                )

    def update_job_tracking(
        self,
        job_id: int,
        *,
        application_stage: str | None = None,
        user_notes: str | None = None,
        checklist: list[dict[str, Any]] | None = None,
    ) -> None:
        updates: list[str] = []
        params: list[Any] = []
        if application_stage is not None:
            updates.append("application_stage = ?")
            params.append(application_stage)
        if user_notes is not None:
            updates.append("user_notes = ?")
            params.append(user_notes)
        if checklist is not None:
            updates.append("checklist_json = ?")
            params.append(json.dumps(checklist, ensure_ascii=False))
        if not updates:
            return
        params.append(job_id)
        with self._connect() as conn:
            conn.execute(f"UPDATE jobs SET {', '.join(updates)} WHERE id = ?", params)

    def mark_notified(self, job_ids: list[int]) -> None:
        if not job_ids:
            return
        now = utc_now_iso()
        with self._connect() as conn:
            conn.executemany(
                "UPDATE jobs SET notified_at = ? WHERE id = ?",
                [(now, jid) for jid in job_ids],
            )

    def mark_deadline_reminded(self, job_id: int, threshold_day: int) -> None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT deadline_reminded_json FROM jobs WHERE id = ?", (job_id,)
            ).fetchone()
            if not row:
                return
            existing = json.loads(row["deadline_reminded_json"] or "[]")
            if threshold_day not in existing:
                existing.append(threshold_day)
                conn.execute(
                    "UPDATE jobs SET deadline_reminded_json = ? WHERE id = ?",
                    (json.dumps(sorted(existing)), job_id),
                )

    # --- Follow-Up Alerts (Düzeltme, Ek Süre, Mülakat, Sonuç) ---

    def add_followup_alert(
        self,
        *,
        job_id: int,
        alert_type: str,
        title: str,
        url: str,
        source: str,
    ) -> FollowupAlert | None:
        """Insert a deduplicated follow-up alert for a tracked job. Returns FollowupAlert if newly created, else None."""
        now = utc_now_iso()
        clean_title = (title or "").strip()[:300]
        clean_url = (url or "").strip()
        if not clean_title:
            return None
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO followup_alerts(
                    job_id, alert_type, title, url, source, detected_at, seen
                ) VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (job_id, alert_type or "guncelleme", clean_title, clean_url, source or "", now),
            )
            if cur.rowcount == 0:
                return None
            return FollowupAlert(
                id=int(cur.lastrowid),
                job_id=job_id,
                alert_type=alert_type or "guncelleme",
                title=clean_title,
                url=clean_url,
                source=source or "",
                detected_at=now,
                seen=False,
                notified_at=None,
            )

    def list_followup_alerts(
        self,
        *,
        job_id: int | None = None,
        unseen_only: bool = False,
        limit: int = 100,
    ) -> list[FollowupAlert]:
        clauses: list[str] = []
        params: list[Any] = []
        if job_id is not None:
            clauses.append("f.job_id = ?")
            params.append(job_id)
        if unseen_only:
            clauses.append("f.seen = 0")
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        sql = f"""
            SELECT f.*, j.title AS job_title, j.institution AS job_institution
            FROM followup_alerts f
            JOIN jobs j ON j.id = f.job_id
            {where_sql}
            ORDER BY f.detected_at DESC, f.id DESC
            LIMIT ?
        """
        params.append(limit)
        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            return [
                FollowupAlert(
                    id=int(r["id"]),
                    job_id=int(r["job_id"]),
                    alert_type=r["alert_type"],
                    title=r["title"],
                    url=r["url"],
                    source=r["source"],
                    detected_at=r["detected_at"],
                    seen=bool(r["seen"]),
                    notified_at=r["notified_at"],
                    job_title=r["job_title"] or "",
                    job_institution=r["job_institution"] or "",
                )
                for r in rows
            ]

    def mark_followup_alerts_seen(self, alert_ids: list[int] | None = None) -> None:
        with self._connect() as conn:
            if alert_ids is None:
                conn.execute("UPDATE followup_alerts SET seen = 1 WHERE seen = 0")
            elif alert_ids:
                conn.executemany(
                    "UPDATE followup_alerts SET seen = 1 WHERE id = ?",
                    [(aid,) for aid in alert_ids],
                )

    def mark_followup_alerts_notified(self, alert_ids: list[int]) -> None:
        if not alert_ids:
            return
        now = utc_now_iso()
        with self._connect() as conn:
            conn.executemany(
                "UPDATE followup_alerts SET notified_at = ? WHERE id = ?",
                [(now, aid) for aid in alert_ids],
            )

    def get_unnotified_eligible_jobs(
        self,
        verdicts: list[str] | None = None,
        min_score: int = 0,
        *,
        today: date | None = None,
    ) -> list[JobWithAnalysis]:
        # Strictly notify ONLY verified eligible ('uygun') active jobs
        today_iso = (today or date.today()).isoformat()
        sql = f"""
            SELECT j.*, {_ANALYSIS_SELECT_COLS}
            FROM jobs j
            INNER JOIN analyses a ON a.job_id = j.id
            WHERE j.notified_at IS NULL
              AND j.user_status != 'gizli'
              AND (j.deadline_iso = '' OR j.deadline_iso >= ?)
              AND a.verdict = 'uygun'
            ORDER BY j.first_seen_at DESC
        """
        with self._connect() as conn:
            rows = conn.execute(sql, (today_iso,)).fetchall()
            return [self._row_to_job_with_analysis(r) for r in rows]

    def get_jobs_needing_deadline_reminder(
        self,
        *,
        thresholds: tuple[int, ...] = (3, 1),
        today: date | None = None,
    ) -> list[tuple[JobWithAnalysis, int, int]]:
        ref = today or date.today()
        today_iso = ref.isoformat()
        with self._connect() as conn:
            rows = conn.execute(
                f"""
                SELECT j.*, {_ANALYSIS_SELECT_COLS}
                FROM jobs j
                LEFT JOIN analyses a ON a.job_id = j.id
                WHERE j.deadline_iso != ''
                  AND j.deadline_iso >= ?
                  AND j.user_status NOT IN ('gizli', 'basvuruldu')
                  AND (j.user_status = 'favori' OR a.verdict = 'uygun')
                ORDER BY j.deadline_iso ASC
                """,
                (today_iso,),
            ).fetchall()

        results: list[tuple[JobWithAnalysis, int, int]] = []
        for r in rows:
            item = self._row_to_job_with_analysis(r)
            rem = days_until_deadline(item.job.deadline_iso, today=ref)
            if rem is None or rem < 0:
                continue
            reminded = set(item.job.deadline_reminded_days)
            for th in sorted(thresholds):
                if rem <= th and th not in reminded:
                    results.append((item, rem, th))
                    break
        return results

    def get_stats(self, *, active_only: bool = True, today: date | None = None) -> dict[str, int]:
        today_iso = (today or date.today()).isoformat()
        active_sql = "AND (j.deadline_iso = '' OR j.deadline_iso >= ?)" if active_only else ""
        active_args = (today_iso,) if active_only else ()

        with self._connect() as conn:
            total = conn.execute(
                f"SELECT COUNT(*) FROM jobs j WHERE j.user_status != 'gizli' {active_sql}",
                active_args,
            ).fetchone()[0]
            uygun = conn.execute(
                f"""
                SELECT COUNT(*) FROM jobs j
                JOIN analyses a ON a.job_id = j.id
                WHERE j.user_status != 'gizli' {active_sql} AND a.verdict = 'uygun'
                """,
                active_args,
            ).fetchone()[0]
            kontrol = conn.execute(
                f"""
                SELECT COUNT(*) FROM jobs j
                JOIN analyses a ON a.job_id = j.id
                WHERE j.user_status != 'gizli' {active_sql} AND a.verdict = 'kontrol_et'
                """,
                active_args,
            ).fetchone()[0]
            uygun_degil = conn.execute(
                f"""
                SELECT COUNT(*) FROM jobs j
                JOIN analyses a ON a.job_id = j.id
                WHERE j.user_status != 'gizli' {active_sql} AND a.verdict = 'uygun_degil'
                """,
                active_args,
            ).fetchone()[0]
            expired = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE user_status != 'gizli' AND deadline_iso != '' AND deadline_iso < ?",
                (today_iso,),
            ).fetchone()[0]
            yeni = conn.execute(
                f"SELECT COUNT(*) FROM jobs j WHERE j.user_status = 'yeni' {active_sql}",
                active_args,
            ).fetchone()[0]
            favori = conn.execute(
                f"SELECT COUNT(*) FROM jobs j WHERE j.user_status = 'favori' {active_sql}",
                active_args,
            ).fetchone()[0]
            basvuruldu = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE user_status = 'basvuruldu'"
            ).fetchone()[0]
            unseen_followups = conn.execute(
                "SELECT COUNT(*) FROM followup_alerts WHERE seen = 0"
            ).fetchone()[0]
            return {
                "total": int(total),
                "uygun": int(uygun),
                "kontrol_et": int(kontrol),
                "uygun_degil": int(uygun_degil),
                "kismen_uygun": 0,
                "expired": int(expired),
                "yeni": int(yeni),
                "favori": int(favori),
                "basvuruldu": int(basvuruldu),
                "unseen_followups": int(unseen_followups),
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
            application_start=row["application_start"] or "",
            deadline=row["deadline"],
            deadline_iso=row["deadline_iso"] or "",
            summary=row["summary"],
            raw_text=row["raw_text"],
            pdf_urls=json.loads(row["pdf_urls_json"] or "[]"),
            metadata=json.loads(row["metadata_json"] or "{}"),
            content_hash=row["content_hash"],
            first_seen_at=row["first_seen_at"],
            user_status=row["user_status"],
            application_stage=row["application_stage"] or "hazirlik",
            user_notes=row["user_notes"] or "",
            checklist=json.loads(row["checklist_json"] or "[]"),
            notified_at=row["notified_at"],
            deadline_reminded_days=json.loads(row["deadline_reminded_json"] or "[]"),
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
                evidence_quote=row["evidence_quote"] or "",
                checks=json.loads(row["checks_json"] or "{}"),
                summary=row["a_summary"] or "",
                reasons_for=json.loads(row["reasons_for_json"] or "[]"),
                reasons_against=json.loads(row["reasons_against_json"] or "[]"),
                required_documents=json.loads(row["required_documents_json"] or "[]"),
                osym_codes=json.loads(row["osym_codes_json"] or "[]"),
                extracted_deadline=row["extracted_deadline"] or "",
                extracted_kpss=row["extracted_kpss"] or "",
                interview_status=row["interview_status"] or "",
                quota_count=row["quota_count"] or "",
                application_channel=row["application_channel"] or "",
                salary_or_contract=row["salary_or_contract"] or "",
                model_used=row["model_used"] or "",
                analyzed_at=row["analyzed_at"] or "",
                raw_response=row["raw_response"] or "",
            )
        return JobWithAnalysis(job=job, analysis=analysis)
