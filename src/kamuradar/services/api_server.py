"""Lightweight local REST API server (`kamuradar serve`) for future mobile companion apps."""

from __future__ import annotations

from dataclasses import asdict
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from typing import Any
from urllib.parse import parse_qs, urlparse

from kamuradar import __version__
from kamuradar.analyzer.engine import EligibilityEngine
from kamuradar.core.database import Database
from kamuradar.core.models import JobWithAnalysis, UserProfile
from kamuradar.services.exporter import render_jobs_csv, render_jobs_ics
from kamuradar.services.scanner import ScanService


def _serialize_job_item(item: JobWithAnalysis, *, include_raw: bool = False) -> dict[str, Any]:
    job_dict = asdict(item.job)
    if not include_raw:
        job_dict.pop("raw_text", None)
    ana_dict = asdict(item.analysis) if item.analysis else None
    if ana_dict and not include_raw:
        ana_dict.pop("raw_response", None)
    return {"job": job_dict, "analysis": ana_dict}


def build_api_server(
    db: Database,
    *,
    host: str | None = None,
    port: int | None = None,
    token: str | None = None,
) -> ThreadingHTTPServer:
    settings = db.get_settings()
    bind_host = host or settings.api_host or "127.0.0.1"
    bind_port = int(port if port is not None else settings.api_port or 8765)
    auth_token = (token if token is not None else settings.api_token or "").strip()

    class KamuRadarHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_cors(self) -> None:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")

        def _send_json(self, status: int, data: Any) -> None:
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _send_text(self, status: int, content: str, content_type: str, filename: str = "") -> None:
            payload = content.encode("utf-8")
            self.send_response(status)
            self._send_cors()
            self.send_header("Content-Type", content_type)
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def _check_auth(self) -> bool:
            if not auth_token:
                return True
            hdr = (self.headers.get("Authorization") or "").strip()
            if hdr == f"Bearer {auth_token}":
                return True
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "Geçersiz veya eksik Bearer token."})
            return False

        def _read_json_body(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2_000_000))
            return json.loads(raw.decode("utf-8"))

        def do_OPTIONS(self) -> None:  # noqa: N802
            self.send_response(HTTPStatus.NO_CONTENT)
            self._send_cors()
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/")
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json(HTTPStatus.OK, {"status": "ok", "version": __version__})
                return

            if not self._check_auth():
                return

            if path == "/api/stats":
                active_only = (qs.get("active_only", ["true"])[0]).lower() != "false"
                self._send_json(HTTPStatus.OK, db.get_stats(active_only=active_only))
                return

            if path == "/api/profile":
                self._send_json(HTTPStatus.OK, db.get_profile().to_dict())
                return

            if path == "/api/jobs":
                active_only = (qs.get("active_only", ["true"])[0]).lower() != "false"
                limit = max(1, min(500, int(qs.get("limit", ["100"])[0])))
                items = db.list_jobs(
                    verdict=qs.get("verdict", [None])[0] or None,
                    category=qs.get("category", [None])[0] or None,
                    source=qs.get("source", [None])[0] or None,
                    user_status=qs.get("status", [None])[0] or None,
                    include_hidden=(qs.get("include_hidden", ["false"])[0]).lower() == "true",
                    active_only=active_only,
                    search=qs.get("search", [""])[0],
                    limit=limit,
                )
                self._send_json(
                    HTTPStatus.OK,
                    {"count": len(items), "items": [_serialize_job_item(i) for i in items]},
                )
                return

            m_job = re.match(r"^/api/jobs/(\d+)$", path)
            if m_job:
                item = db.get_job(int(m_job.group(1)))
                if not item:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "İlan bulunamadı."})
                    return
                self._send_json(HTTPStatus.OK, _serialize_job_item(item, include_raw=True))
                return

            if path == "/api/export/calendar.ics":
                items = db.list_jobs(verdict="uygun_ve_kismen", active_only=True, limit=200)
                self._send_text(
                    HTTPStatus.OK,
                    render_jobs_ics(items),
                    "text/calendar; charset=utf-8",
                    filename="kamuradar-ilanlar.ics",
                )
                return

            if path == "/api/export/jobs.csv":
                items = db.list_jobs(active_only=True, limit=500)
                self._send_text(
                    HTTPStatus.OK,
                    render_jobs_csv(items),
                    "text/csv; charset=utf-8",
                    filename="kamuradar-ilanlar.csv",
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Uç nokta bulunamadı."})

        def do_PATCH(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            path = urlparse(self.path).path.rstrip("/")
            m_job = re.match(r"^/api/jobs/(\d+)$", path)
            if not m_job:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "Uç nokta bulunamadı."})
                return
            job_id = int(m_job.group(1))
            if not db.get_job(job_id):
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "İlan bulunamadı."})
                return
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Geçersiz JSON: {exc}"})
                return

            if "user_status" in body:
                db.set_job_status(job_id, str(body["user_status"]))
            db.update_job_tracking(
                job_id,
                application_stage=body.get("application_stage"),
                user_notes=body.get("user_notes"),
                checklist=body.get("checklist"),
            )
            updated = db.get_job(job_id)
            self._send_json(
                HTTPStatus.OK,
                _serialize_job_item(updated, include_raw=False) if updated else {},
            )

        def do_PUT(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            path = urlparse(self.path).path.rstrip("/")
            if path == "/api/profile":
                try:
                    body = self._read_json_body()
                    profile = UserProfile.from_dict(body)
                    db.save_profile(profile)
                    self._send_json(HTTPStatus.OK, profile.to_dict())
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Uç nokta bulunamadı."})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            path = urlparse(self.path).path.rstrip("/")

            if path == "/api/scan":
                try:
                    body = self._read_json_body()
                except Exception:
                    body = {}
                summary = ScanService(db).run_scan(
                    notify=bool(body.get("notify", True)),
                    analyze_limit=int(body.get("limit", 30)),
                )
                self._send_json(HTTPStatus.OK, asdict(summary))
                return

            m_ask = re.match(r"^/api/jobs/(\d+)/ask$", path)
            if m_ask:
                job_id = int(m_ask.group(1))
                item = db.get_job(job_id)
                if not item:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": "İlan bulunamadı."})
                    return
                try:
                    body = self._read_json_body()
                    question = str(body.get("question") or "").strip()
                    if not question:
                        self._send_json(HTTPStatus.BAD_REQUEST, {"error": "question alanı boş olamaz."})
                        return
                    engine = EligibilityEngine(db.get_settings())
                    answer = engine.ask_question(
                        item.job,
                        db.get_profile(),
                        question,
                        history=body.get("history") or [],
                    )
                    self._send_json(HTTPStatus.OK, {"answer": answer})
                except Exception as exc:
                    self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Uç nokta bulunamadı."})

    return ThreadingHTTPServer((bind_host, bind_port), KamuRadarHandler)
