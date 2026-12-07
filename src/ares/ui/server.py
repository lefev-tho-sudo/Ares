from __future__ import annotations

import hashlib
import ipaddress
import json
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import urllib.parse
import webbrowser
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from .. import __version__
from ..ai import OllamaClient
from ..adaptive import AdaptiveService
from ..config import Settings
from ..discovery import DiscoveryService
from ..discovery.service import SyncAlreadyRunning
from ..discovery.models import FeedValidationError, parse_feed
from ..learning import LearningService
from ..phase3.reports import REPORT_FORMATS, ReportGenerator
from ..phase3.scope import ScopeManager
from ..phase4.models import AnalysisStatus
from ..phase4.service import IntelligenceService
from ..rag.ollama import OllamaLocalClient
from ..rag.repository import RagRepository
from ..storage import Storage
from ..workflows import WorkflowError, WorkflowService
from ..update import UpdateManager

MAX_REQUEST_BYTES = 11 * 1024 * 1024
MAX_REPORT_BYTES = 2 * 1024 * 1024
NETWORK_MODES = frozenset({"offline", "direct", "tor"})
RESEARCHER_API_SOURCE_TYPES = frozenset(
    {"bugcrowd-api", "hackerone-api", "intigriti-api"}
)
_PROGRAM_ID_PATH = re.compile(r"^/api/programs/([1-9][0-9]*)/authorize$")
_WORKFLOW_ID_PATH = re.compile(r"^/api/workflows/([1-9][0-9]*)$")
_INTEL_REVIEW_PATH = re.compile(r"^/api/intel/([1-9][0-9]*)/review$")
_REPORT_ID_PATH = re.compile(r"^/api/reports/([1-9][0-9]*)$")
_MEMORY_ITEM_PATH = re.compile(r"^/api/memory/experiences/([1-9][0-9]*)$")


class _UIRequestError(ValueError):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


class AresUIServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        settings: Settings,
        storage: Storage,
        logger: logging.Logger,
    ) -> None:
        self.settings = settings
        self.storage = storage
        self.logger = logger
        self.token = secrets.token_urlsafe(32)
        self.launch_token = secrets.token_urlsafe(32)
        self.launch_lock = threading.Lock()
        super().__init__(address, _UIRequestHandler)


class _UIRequestHandler(BaseHTTPRequestHandler):
    server: AresUIServer
    protocol_version = "HTTP/1.1"
    server_version = "ARES"
    sys_version = ""

    def do_GET(self) -> None:
        if not self._check_host():
            return
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path in {"/", "/index.html"}:
            set_session_cookie = False
            if not self._has_session():
                try:
                    launch_values = urllib.parse.parse_qs(
                        parsed.query, max_num_fields=4
                    ).get("launch", [])
                except ValueError:
                    self._send_json(400, {"error": "Invalid launch URL"})
                    return
                if len(launch_values) != 1 or not self._consume_launch_token(
                    launch_values[0]
                ):
                    self._send_json(403, {"error": "Open the one-time ARES launch link"})
                    return
                set_session_cookie = True
            page = (_UI_DIR / "index.html").read_text(encoding="utf-8")
            token_meta = (
                f'<meta name="ares-api-token" content="{self.server.token}">'
            )
            page = page.replace("</head>", f"  {token_meta}\n</head>", 1)
            headers = {}
            if set_session_cookie:
                headers["Set-Cookie"] = (
                    f"ares_session={self.server.token}; HttpOnly; SameSite=Strict; "
                    "Path=/; Max-Age=14400"
                )
            self._send(
                200,
                page.encode("utf-8"),
                "text/html; charset=utf-8",
                extra_headers=headers,
            )
            return
        if parsed.path == "/ui.js":
            if not self._has_session():
                self._send_json(403, {"error": "Open the one-time ARES launch link"})
                return
            self._send(
                200,
                (_UI_DIR / "ui.js").read_bytes(),
                "text/javascript; charset=utf-8",
            )
            return
        if not self._authorize_request(require_origin=False):
            return

        try:
            query = urllib.parse.parse_qs(parsed.query, max_num_fields=20)
            if parsed.path == "/api/state":
                self._send_json(200, self._state())
            elif parsed.path == "/api/dashboard":
                self._send_json(200, self._dashboard())
            elif parsed.path == "/api/programs":
                self._send_json(200, self._programs(query))
            elif parsed.path == "/api/sync":
                self._send_json(200, self._sync_state())
            elif parsed.path == "/api/workflows":
                self._send_json(200, self._workflows())
            elif match := _WORKFLOW_ID_PATH.fullmatch(parsed.path):
                try:
                    value = WorkflowService(self.server.storage).get_run(int(match[1]))
                except ValueError as exc:
                    raise _UIRequestError(404, str(exc)) from exc
                self._send_json(200, value)
            elif parsed.path == "/api/intel":
                self._send_json(200, self._intel(query))
            elif parsed.path == "/api/memory":
                self._send_json(200, self._memory(query))
            elif match := _MEMORY_ITEM_PATH.fullmatch(parsed.path):
                experience = AdaptiveService(self.server.storage).get_experience(
                    int(match[1])
                )
                if experience is None:
                    raise _UIRequestError(404, "Experience not found")
                self._send_json(200, experience)
            elif parsed.path == "/api/reports":
                self._send_json(200, self._reports())
            elif match := _REPORT_ID_PATH.fullmatch(parsed.path):
                try:
                    value = self._report_content(int(match[1]))
                except ValueError as exc:
                    raise _UIRequestError(404, str(exc)) from exc
                self._send_json(200, value)
            elif parsed.path == "/api/settings":
                self._send_json(200, self._settings())
            else:
                self._send_json(404, {"error": "Not found"})
        except _UIRequestError as exc:
            self._send_json(exc.status, {"error": str(exc)})
        except ValueError as exc:
            self._send_json(400, {"error": str(exc)})
        except (OSError, sqlite3.Error) as exc:
            self.server.logger.exception("ARES UI request failed: %s", parsed.path)
            self._send_json(500, {"error": str(exc)})

    def do_POST(self) -> None:
        if not self._check_host():
            return
        if not self._authorize_request(require_origin=True):
            return
        try:
            body = self._read_json()
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path == "/api/network-mode":
                self._send_json(200, self._set_network_mode(body))
            elif parsed.path == "/api/settings":
                self._send_json(200, self._save_settings(body))
            elif parsed.path == "/api/settings/test-ollama":
                self._send_json(200, self._test_ollama(body))
            elif parsed.path == "/api/settings/backup":
                self._send_json(201, self._create_backup(body))
            elif parsed.path == "/api/sync":
                self._send_json(200, self._sync(body))
            elif parsed.path == "/api/feeds":
                self._send_json(201, self._import_feed(body))
            elif parsed.path == "/api/workflows":
                self._send_json(201, self._run_workflow(body))
            elif parsed.path == "/api/reports":
                self._send_json(201, self._create_report(body))
            elif match := _PROGRAM_ID_PATH.fullmatch(parsed.path):
                self._send_json(
                    200, self._authorize_program(int(match[1]), body)
                )
            elif match := _INTEL_REVIEW_PATH.fullmatch(parsed.path):
                self._send_json(
                    200, self._review_intel_match(int(match[1]), body)
                )
            else:
                self._send_json(404, {"error": "Not found"})
        except WorkflowError as exc:
            self._send_json(409, {"error": str(exc)})
        except SyncAlreadyRunning as exc:
            self._send_json(409, {"error": str(exc)})
        except (ValueError, KeyError, TypeError, FeedValidationError) as exc:
            self._send_json(400, {"error": str(exc)})
        except (OSError, sqlite3.Error) as exc:
            path = urllib.parse.urlsplit(self.path).path
            self.server.logger.exception("ARES UI operation failed: %s", path)
            self._send_json(500, {"error": str(exc)})

    def log_message(self, fmt: str, *args: object) -> None:
        path = urllib.parse.urlsplit(self.path).path
        self.server.logger.info("ARES UI request: %s %s", self.command, path)

    def _check_host(self) -> bool:
        expected = f"127.0.0.1:{self.server.server_port}"
        if self.headers.get("Host", "").casefold() == expected.casefold():
            return True
        self._send_json(403, {"error": "Host is not allowed"})
        return False

    def _authorize_request(self, *, require_origin: bool) -> bool:
        if not self._has_session():
            self._send_json(403, {"error": "Local UI session is required"})
            return False
        expected_origin = f"http://127.0.0.1:{self.server.server_port}"
        origin = self.headers.get("Origin")
        if (require_origin and origin != expected_origin) or (
            origin is not None and origin != expected_origin
        ):
            self._send_json(403, {"error": "Origin is not allowed"})
            return False
        supplied = self.headers.get("X-ARES-Token", "")
        if not secrets.compare_digest(supplied, self.server.token):
            self._send_json(403, {"error": "Local UI authentication required"})
            return False
        return True

    def _has_session(self) -> bool:
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        session = cookie.get("ares_session")
        return bool(
            session
            and secrets.compare_digest(session.value, self.server.token)
        )

    def _consume_launch_token(self, value: str) -> bool:
        with self.server.launch_lock:
            if not secrets.compare_digest(value, self.server.launch_token):
                return False
            self.server.launch_token = ""
            return True

    def _read_json(self) -> dict[str, Any]:
        if self.headers.get("Transfer-Encoding") is not None:
            raise ValueError("Transfer-Encoding is not supported")
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ValueError("Content-Length is required")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length") from exc
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError("Request body exceeds the allowed size")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Content-Type must be application/json")
        try:
            value = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
            raise ValueError("Request body must be valid UTF-8 JSON") from exc
        if not isinstance(value, dict):
            raise ValueError("Request body must be a JSON object")
        return value

    def _send_json(self, status: int, value: object) -> None:
        self._send(
            status,
            json.dumps(value, ensure_ascii=False, default=_json_default).encode("utf-8"),
            "application/json; charset=utf-8",
        )

    def _send(
        self,
        status: int,
        content: bytes,
        content_type: str,
        *,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "font-src 'self'; img-src 'self' data:; connect-src 'self'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'",
        )
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(content)

    def _state(self) -> dict[str, Any]:
        healthy, detail = OllamaClient(
            self.server.settings.ollama_url,
            self.server.settings.ollama_model,
        ).health()
        with self.server.storage.connect() as connection:
            schema_version = int(
                connection.execute("PRAGMA user_version").fetchone()[0]
            )
        return {
            "network_mode": self.server.storage.get_setting(
                "network_mode", self.server.settings.network_mode.value
            ),
            "ollama": {
                "reachable": healthy,
                "model": self.server.settings.ollama_model,
                "detail": detail,
            },
            "schema_version": schema_version,
        }

    def _dashboard(self) -> dict[str, Any]:
        today = date.today()
        first_day = today - timedelta(days=13)
        day_keys = [
            (first_day + timedelta(days=offset)).isoformat()
            for offset in range(14)
        ]
        with self.server.storage.connect() as connection:
            counts = {
                "programs": _count(connection, "programs"),
                "missions": _count(connection, "workflow_runs"),
                "analyses": _count(connection, "analysis_run_snapshots"),
                "potential_matches": _count(connection, "intelligence_matches"),
                "human_validated_matches": int(connection.execute(
                    "SELECT COUNT(*) FROM intelligence_matches "
                    "WHERE decision_status='VALIDATED'"
                ).fetchone()[0]),
                "reports": _count(connection, "reports"),
                "cve_alerts": int(connection.execute(
                    "SELECT COUNT(*) FROM learning_experiences "
                    "WHERE experience_type='cve_monitor_alert'"
                ).fetchone()[0]),
            }
            failed_syncs = [
                dict(row)
                for row in connection.execute(
                    "SELECT id, source_name, started_at, completed_at, status, error "
                    "FROM sync_runs WHERE status='failed' "
                    "ORDER BY id DESC LIMIT 10"
                ).fetchall()
            ]
            pending_reviews = int(connection.execute(
                "SELECT COUNT(*) FROM intelligence_matches "
                "WHERE decision_status IS NULL "
                "OR decision_status IN ('UNVERIFIED','NEEDS_REVIEW')"
            ).fetchone()[0])
            recent = []
            for row in connection.execute(
                "SELECT s.run_id AS id, s.program_id, p.name AS program_name, "
                "s.created_at AS timestamp, 'analysis' AS type, "
                "'Analyse locale enregistrée' AS title "
                "FROM analysis_run_snapshots s "
                "LEFT JOIN programs p ON p.id=s.program_id "
                "ORDER BY s.created_at DESC LIMIT 8"
            ).fetchall():
                recent.append(dict(row))
            for row in connection.execute(
                "SELECT w.id, w.program_id, p.name AS program_name, "
                "w.updated_at AS timestamp, 'mission' AS type, "
                "('Workflow ' || w.status) AS title "
                "FROM workflow_runs w LEFT JOIN programs p ON p.id=w.program_id "
                "ORDER BY w.updated_at DESC LIMIT 8"
            ).fetchall():
                recent.append(dict(row))
            for row in connection.execute(
                "SELECT id, source_name AS program_name, started_at AS timestamp, "
                "'sync' AS type, ('Synchronisation ' || status) AS title, status, error "
                "FROM sync_runs ORDER BY id DESC LIMIT 8"
            ).fetchall():
                recent.append(dict(row))
            for row in connection.execute(
                "SELECT id, path AS program_name, created_at AS timestamp, "
                "'report' AS type, ('Rapport ' || format) AS title "
                "FROM reports ORDER BY id DESC LIMIT 8"
            ).fetchall():
                recent.append(dict(row))
            recent.sort(key=lambda item: str(item.get("timestamp") or ""), reverse=True)

            analysis_daily = {
                row["day"]: int(row["count"])
                for row in connection.execute(
                    "SELECT substr(created_at,1,10) AS day, COUNT(*) AS count "
                    "FROM analysis_run_snapshots WHERE created_at>=? "
                    "GROUP BY substr(created_at,1,10)",
                    (first_day.isoformat(),),
                ).fetchall()
            }
            workflow_daily = {
                row["day"]: int(row["count"])
                for row in connection.execute(
                    "SELECT substr(created_at,1,10) AS day, COUNT(*) AS count "
                    "FROM workflow_runs WHERE created_at>=? "
                    "GROUP BY substr(created_at,1,10)",
                    (first_day.isoformat(),),
                ).fetchall()
            }
            sync_daily = {
                row["day"]: int(row["count"])
                for row in connection.execute(
                    "SELECT substr(started_at,1,10) AS day, COUNT(*) AS count "
                    "FROM sync_runs WHERE started_at>=? "
                    "GROUP BY substr(started_at,1,10)",
                    (first_day.isoformat(),),
                ).fetchall()
            }
        adaptive = AdaptiveService(self.server.storage).dashboard()
        system = self._system_status()
        monitor = adaptive["cve_monitor"]
        alerts = [
            {
                "kind": "sync_error",
                "severity": "danger",
                "title": f"Échec de synchronisation — {item['source_name']}",
                "detail": item.get("error") or "Consultez l’historique de synchronisation.",
                "timestamp": item["started_at"],
            }
            for item in failed_syncs
        ]
        if pending_reviews:
            alerts.append({
                "kind": "human_review",
                "severity": "warning",
                "title": "Revue humaine nécessaire",
                "detail": f"{pending_reviews} corrélation(s) attendent une décision.",
                "timestamp": None,
            })
        if not system["ollama"]["reachable"]:
            alerts.append({
                "kind": "ollama",
                "severity": "warning",
                "title": "Ollama indisponible",
                "detail": system["ollama"]["detail"],
                "timestamp": None,
            })
        if monitor["watchlist"] and monitor["last_run"] is None:
            alerts.append({
                "kind": "cve_monitor",
                "severity": "warning",
                "title": "Surveillance CVE jamais exécutée",
                "detail": "La liste de veille est configurée mais aucun passage n’est enregistré.",
                "timestamp": None,
            })
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "counts": counts,
            "system": system,
            "alerts": alerts[:20],
            "recent_activity": recent[:20],
            "charts": {
                "days": day_keys,
                "analyses": [analysis_daily.get(day, 0) for day in day_keys],
                "missions": [workflow_daily.get(day, 0) for day in day_keys],
                "synchronizations": [sync_daily.get(day, 0) for day in day_keys],
            },
            "analysis_history": adaptive,
        }

    def _system_status(self) -> dict[str, Any]:
        healthy, detail = OllamaClient(
            self.server.settings.ollama_url,
            self.server.settings.ollama_model,
        ).health()
        with self.server.storage.connect() as connection:
            db_check = str(connection.execute("PRAGMA quick_check").fetchone()[0])
            connector_rows = connection.execute(
                "SELECT id, name, source_type, enabled, last_attempt_at, "
                "last_success_at, last_status, last_error FROM discovery_sources "
                "ORDER BY name"
            ).fetchall()
            audit_rows = connection.execute(
                "SELECT timestamp, tool, result, error, network_mode, "
                "authorization_verified FROM audit_logs "
                "WHERE tool LIKE 'scope%' OR tool LIKE 'workflow%' "
                "OR tool LIKE 'intel:review%' OR tool LIKE 'ui%' "
                "ORDER BY id DESC LIMIT 20"
            ).fetchall()
        supported_types = {
            "local-json": "Feed JSON local",
            "bugcrowd-api": "Bugcrowd Researcher API",
            "hackerone-api": "HackerOne Researcher API",
            "intigriti-api": "Intigriti Researcher API",
        }
        connectors = [
            {
                "id": int(row["id"]),
                "name": row["name"],
                "source_type": row["source_type"],
                "supported": row["source_type"] in supported_types,
                "kind": supported_types.get(row["source_type"], "Source"),
                "enabled": bool(row["enabled"]),
                "last_attempt_at": row["last_attempt_at"],
                "last_success_at": row["last_success_at"],
                "last_status": row["last_status"],
                "last_error": row["last_error"],
            }
            for row in connector_rows
        ]
        backup_files = []
        if self.server.settings.backup_dir.is_dir():
            backup_files = sorted(
                (
                    {
                        "name": path.name,
                        "size_bytes": path.stat().st_size,
                        "modified_at": datetime.fromtimestamp(
                            path.stat().st_mtime, timezone.utc
                        ).isoformat(),
                    }
                    for path in self.server.settings.backup_dir.glob("ares-*.sqlite3")
                    if path.is_file()
                ),
                key=lambda item: item["modified_at"],
                reverse=True,
            )[:10]
        db_size = (
            self.server.settings.db_path.stat().st_size
            if self.server.settings.db_path.is_file()
            else 0
        )
        return {
            "engine": {"status": "ready", "version": __version__},
            "api": {
                "status": "ready",
                "bind_address": f"127.0.0.1:{self.server.server_port}",
                "authenticated": True,
                "cors": "disabled; same-origin requests only",
            },
            "ollama": {
                "reachable": healthy,
                "url": self.server.settings.ollama_url,
                "model": self.server.settings.ollama_model,
                "detail": detail,
            },
            "database": {
                "status": "healthy" if db_check == "ok" else "error",
                "integrity": db_check,
                "path": str(self.server.settings.db_path),
                "size_bytes": db_size,
                "schema_version": _schema_version(self.server.storage),
                "backup_dir": str(self.server.settings.backup_dir),
                "backups": backup_files,
                "last_backup": backup_files[0] if backup_files else None,
            },
            "connectors": connectors,
            "audit_events": [dict(row) for row in audit_rows],
            "application": {
                "version": __version__,
                "frontend": "ARES local HTML/JavaScript",
                "backend": f"Python {sys.version.split()[0]}",
                "platform": sys.platform,
                "log_path": str(self.server.settings.log_path),
                "log_size_bytes": (
                    self.server.settings.log_path.stat().st_size
                    if self.server.settings.log_path.is_file()
                    else 0
                ),
                "updates": UpdateManager(
                    self.server.storage, self.server.settings.home / "cache"
                ).status(),
            },
            "protections": {
                "loopback_only": True,
                "session_authentication": True,
                "cors_enabled": False,
                "human_review_required": True,
                "scope_enforced_by_backend": True,
            },
        }

    def _memory(self, query: dict[str, list[str]]) -> dict[str, Any]:
        adaptive = AdaptiveService(self.server.storage)
        experiences = adaptive.list_experiences(
            limit=200,
            query=_query_value(query, "search"),
            experience_type=_query_value(query, "type") or None,
            validation=_query_value(query, "validation") or "all",
            date_from=_query_value(query, "date_from") or None,
            date_to=_query_value(query, "date_to") or None,
        )
        learning = LearningService(self.server.storage)
        feedback = learning.list_feedback(limit=100)
        performance = adaptive.recommendation_performance()
        rag = RagRepository(self.server.storage).index_status()
        with self.server.storage.connect() as connection:
            totals = {
                "experiences": _count(connection, "learning_experiences"),
                "validated_experiences": int(connection.execute(
                    "SELECT COUNT(*) FROM learning_experiences WHERE validated=1"
                ).fetchone()[0]),
                "feedback": _count(connection, "learning_feedback"),
                "validated_feedback": int(connection.execute(
                    "SELECT COUNT(*) FROM learning_feedback "
                    "WHERE validation_level='human_validated'"
                ).fetchone()[0]),
                "knowledge_documents": _count(connection, "knowledge_documents"),
            }
            types = [
                row["experience_type"]
                for row in connection.execute(
                    "SELECT DISTINCT experience_type FROM learning_experiences "
                    "ORDER BY experience_type COLLATE NOCASE"
                ).fetchall()
            ]
            last_updated = connection.execute(
                "SELECT MAX(created_at) FROM ("
                "SELECT created_at FROM learning_experiences UNION ALL "
                "SELECT created_at FROM learning_feedback)"
            ).fetchone()[0]
            knowledge = [
                dict(row)
                for row in connection.execute(
                    "SELECT d.id, d.title, d.document_type, d.origin_uri, "
                    "d.verification_status, d.confidence, d.retrieved_at, "
                    "s.name AS source_name, "
                    "EXISTS(SELECT 1 FROM rag_chunks c "
                    "WHERE c.document_id=d.id AND c.is_active=1) AS indexed "
                    "FROM knowledge_documents d "
                    "LEFT JOIN knowledge_sources s ON s.id=d.source_id "
                    "WHERE d.obsolete=0 ORDER BY d.retrieved_at DESC LIMIT 20"
                ).fetchall()
            ]
        return {
            "overview": {
                **totals,
                "recommendations_reviewed": performance["total_reviewed"],
                "indexed_documents": rag["indexed_documents"],
                "active_chunks": rag["active_chunks"],
                "last_updated": last_updated,
            },
            "experience_types": types,
            "experiences": experiences,
            "feedback": feedback,
            "recommendation_performance": performance,
            "knowledge": knowledge,
            "index_status": rag,
            "transparency": {
                "experience": "Expérience enregistrée; elle ne devient pas automatiquement une règle.",
                "validated": "Validation humaine explicite; ne prouve pas l’exploitabilité.",
                "unvalidated": "Entrée non validée, à traiter comme hypothèse.",
                "knowledge": "Document local avec provenance et statut de vérification distincts.",
            },
        }

    def _settings(self) -> dict[str, Any]:
        url_locked = "ARES_OLLAMA_URL" in os.environ
        model_locked = "ARES_OLLAMA_MODEL" in os.environ
        models: list[dict[str, object]] = []
        model_error = None
        try:
            models = list(
                OllamaLocalClient(
                    self.server.settings.ollama_url, timeout=3.0
                ).list_models()
            )
        except (OSError, ValueError, RuntimeError) as exc:
            model_error = str(exc)
        system = self._system_status()
        return {
            "ai": {
                "url": self.server.settings.ollama_url,
                "model": self.server.settings.ollama_model,
                "embedding_model": self.server.settings.ollama_embedding_model,
                "models": models,
                "model_error": model_error,
                "url_locked": url_locked,
                "model_locked": model_locked,
                "parameters": {
                    "temperature": "Not configurable by current ARES services",
                    "context_size": "RAG controls context internally; no global setting",
                },
            },
            "system": system,
            "network_mode": self.server.storage.get_setting(
                "network_mode", self.server.settings.network_mode.value
            ),
        }

    def _save_settings(self, body: dict[str, Any]) -> dict[str, Any]:
        if not body or set(body) - {"ollama_url", "ollama_model"}:
            raise ValueError("Only Ollama URL and installed model can be changed here")
        if "ollama_url" in body and "ARES_OLLAMA_URL" in os.environ:
            raise ValueError("Ollama URL is managed by ARES_OLLAMA_URL")
        if "ollama_model" in body and "ARES_OLLAMA_MODEL" in os.environ:
            raise ValueError("Ollama model is managed by ARES_OLLAMA_MODEL")
        url = body.get("ollama_url", self.server.settings.ollama_url)
        model = body.get("ollama_model", self.server.settings.ollama_model)
        if not isinstance(url, str):
            raise ValueError("Ollama URL must be a string")
        url = _validate_ollama_url(url)
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("Ollama model name must contain 1 to 200 characters")
        models = OllamaLocalClient(url, timeout=3.0).list_models()
        if model not in {str(item["name"]) for item in models}:
            raise ValueError(
                "Selected model is not installed at this local Ollama endpoint; "
                "ARES will not download models"
            )
        if "ollama_url" in body:
            self.server.storage.set_setting("ui.ollama_url", url)
        if "ollama_model" in body:
            self.server.storage.set_setting("ui.ollama_model", model)
        self.server.settings = replace(
            self.server.settings, ollama_url=url, ollama_model=model
        )
        self.server.storage.audit(
            tool="ui:settings",
            authorization_verified=0,
            result="ollama_configuration_updated",
        )
        return self._settings()

    def _test_ollama(self, body: dict[str, Any]) -> dict[str, Any]:
        if set(body) - {"ollama_url", "ollama_model"}:
            raise ValueError("Only a local Ollama URL and model can be tested")
        url = body.get("ollama_url", self.server.settings.ollama_url)
        model = body.get("ollama_model", self.server.settings.ollama_model)
        if not isinstance(url, str):
            raise ValueError("Ollama URL must be a string")
        url = _validate_ollama_url(url)
        if not isinstance(model, str) or not model.strip() or len(model) > 200:
            raise ValueError("Ollama model name must contain 1 to 200 characters")
        models = OllamaLocalClient(url, timeout=3.0).list_models()
        available = [str(item["name"]) for item in models]
        return {
            "reachable": True,
            "url": url,
            "model": model,
            "model_available": model in available,
            "installed_models": available,
            "message": (
                "Ollama local API is reachable."
                if model in available
                else "Ollama is reachable, but this model is not installed."
            ),
        }

    def _create_backup(self, body: dict[str, Any]) -> dict[str, Any]:
        if body.get("confirmed") is not True:
            raise ValueError("Explicit confirmation is required to create a backup")
        path = self.server.storage.backup(self.server.settings.backup_dir)
        self.server.storage.audit(
            tool="ui:backup",
            authorization_verified=0,
            result="database_backup_created",
        )
        return {
            "name": path.name,
            "path": str(path),
            "size_bytes": path.stat().st_size,
            "created_at": datetime.fromtimestamp(
                path.stat().st_mtime, timezone.utc
            ).isoformat(),
        }

    def _programs(self, query: dict[str, list[str]]) -> list[dict[str, Any]]:
        search = _query_value(query, "search")
        platform = _query_value(query, "platform")
        service = DiscoveryService(self.server.storage)
        scope = ScopeManager(self.server.storage)
        result = []
        for row in service.search_programs(search, platform):
            program_id = int(row["id"])
            rules = [dict(item) for item in scope.rules(program_id)]
            approval = scope.approval(program_id)
            included = [
                item["rule"] for item in rules
                if item["rule_type"] == "included" and item["allowed"]
            ]
            excluded = [
                item["rule"] for item in rules
                if item["rule_type"] == "excluded" or not item["allowed"]
            ]
            decision = (
                scope.check(program_id, str(included[0])).reason
                if included
                else "no included scope rule"
            )
            auth_status = (
                "authorized" if decision == "authorized by reviewed program scope"
                else "scope_changed" if "changed" in decision
                else "pending"
            )
            result.append(
                {
                    "id": program_id,
                    "name": row["name"],
                    "company": row["company"],
                    "platform": row["platform"],
                    "visibility": row["visibility"] or "unknown",
                    "status": row["status"],
                    "official_url": row["policy_url"],
                    "auth_status": auth_status,
                    "policy_reviewed": bool(approval and approval["policy_reviewed"]),
                    "invitation_verified": bool(
                        approval and approval["invitation_verified"]
                    ),
                    "allow_active": bool(approval and approval["active_allowed"]),
                    "review_note": approval["note"] if approval else "",
                    "fingerprint": (
                        approval["scope_fingerprint"] if approval else None
                    ),
                    "in_scope": included,
                    "out_of_scope": excluded,
                }
            )
        return result

    def _set_network_mode(self, body: dict[str, Any]) -> dict[str, str]:
        mode = body.get("mode")
        if mode not in NETWORK_MODES:
            raise ValueError("Network mode must be offline, direct, or tor")
        self.server.storage.set_setting("network_mode", mode)
        self.server.storage.audit(
            network_mode=mode,
            tool="ui",
            result="network_mode_changed",
        )
        return {"network_mode": mode}

    def _sync_state(self) -> dict[str, Any]:
        service = DiscoveryService(self.server.storage)
        sources = [
            {
                "id": row["id"],
                "name": row["name"],
                "source_type": row["source_type"],
                "enabled": bool(row["enabled"]),
                "added_at": row["added_at"],
            }
            for row in service.list_sources()
        ]
        return {
            "config": service.config(),
            "sources": sources,
            "history": [dict(row) for row in service.history(limit=50)],
        }

    def _sync(self, body: dict[str, Any]) -> list[dict[str, Any]]:
        service = DiscoveryService(self.server.storage)
        remote_enabled = any(
            row["source_type"] in RESEARCHER_API_SOURCE_TYPES and row["enabled"]
            for row in service.list_sources()
        )
        mode = self.server.storage.get_setting(
            "network_mode", self.server.settings.network_mode.value
        )
        if remote_enabled and body.get("confirm_external") is not True:
            raise ValueError(
                "Confirm that sync may contact an enabled researcher API"
            )
        if remote_enabled and mode != "direct":
            raise ValueError(
                f"External synchronization requires direct network mode, not {mode}"
            )
        return [
            result.__dict__
            for result in service.sync_all()
        ]

    def _import_feed(self, body: dict[str, Any]) -> dict[str, Any]:
        name = body.get("name")
        content = body.get("content")
        if not isinstance(name, str) or not isinstance(content, str):
            raise ValueError("Feed name and JSON content are required")
        raw = content.encode("utf-8")
        from ..discovery.connectors import MAX_FEED_BYTES

        if len(raw) > MAX_FEED_BYTES:
            raise ValueError(f"Feed exceeds the {MAX_FEED_BYTES}-byte size limit")
        try:
            payload = json.loads(content)
        except (json.JSONDecodeError, RecursionError) as exc:
            raise FeedValidationError(f"Invalid JSON feed: {exc}") from exc
        feed_dir = self.server.settings.home / "feeds"
        feed_dir.mkdir(parents=True, exist_ok=True)
        clean_name = re.sub(r"[^A-Za-z0-9._-]+", "-", Path(name).stem).strip(".-")
        clean_name = clean_name[:80] or "local-feed"
        path = feed_dir / f"{clean_name}-{uuid4().hex[:12]}.json"
        parse_feed(payload, source_name=clean_name, provenance=str(path))
        path.write_bytes(raw)
        try:
            source_id = DiscoveryService(self.server.storage).register_local_feed(
                path, clean_name
            )
        except (OSError, sqlite3.Error):
            path.unlink(missing_ok=True)
            raise
        return {
            "source_id": source_id,
            "name": clean_name,
            "program_count": len(payload.get("programs", []))
            if isinstance(payload, dict)
            else len(payload),
            "message": "Feed registered. Run synchronization to import its programs.",
        }

    def _workflows(self) -> list[dict[str, Any]]:
        service = WorkflowService(self.server.storage)
        discovery = DiscoveryService(self.server.storage)
        result = []
        for run in service.list_runs(limit=100):
            program = discovery.get_program(int(run["program_id"]))
            result.append(
                {
                    **run,
                    "program_name": program["name"] if program else "Unknown program",
                    "display_id": f"RUN-{int(run['id']):06d}",
                }
            )
        return result

    def _run_workflow(self, body: dict[str, Any]) -> dict[str, Any]:
        program_id = _positive_int(body.get("program_id"), "program_id")
        report_format = body.get("format", "markdown")
        if report_format not in {"json", "markdown"}:
            raise ValueError("Workflow format must be json or markdown")
        return WorkflowService(self.server.storage).run(
            program_id, report_format=report_format
        )

    def _intel(self, query: dict[str, list[str]]) -> list[dict[str, Any]]:
        service = IntelligenceService(self.server.storage)
        program_value = _query_value(query, "program_id")
        if program_value:
            program_ids = [_positive_int(program_value, "program_id")]
        else:
            with self.server.storage.connect() as connection:
                program_ids = [
                    int(row["program_id"])
                    for row in connection.execute(
                        "SELECT DISTINCT program_id FROM intelligence_matches "
                        "WHERE program_id IS NOT NULL ORDER BY program_id"
                    ).fetchall()
                ]
        discovery = DiscoveryService(self.server.storage)
        matches = []
        for program_id in program_ids:
            program = discovery.get_program(program_id)
            name = program["name"] if program else "Unknown program"
            for item in service.matches_for_program(program_id):
                item["program_name"] = name
                item["program_id"] = program_id
                matches.append(item)
                if len(matches) >= 500:
                    return matches
        return matches

    def _review_intel_match(self, match_id: int, body: dict[str, Any]) -> dict[str, Any]:
        if body.get("human_confirmed") is not True:
            raise ValueError("Explicit human confirmation is required to save a review")
        status = body.get("status")
        if not isinstance(status, str) or status not in {
            value.value for value in AnalysisStatus
        }:
            raise ValueError("Review status is invalid")
        note = body.get("note")
        if not isinstance(note, str):
            raise ValueError("A review note is required")
        return IntelligenceService(self.server.storage).review_match(
            match_id, status, note
        )

    def _reports(self) -> list[dict[str, Any]]:
        with self.server.storage.connect() as connection:
            rows = connection.execute(
                "SELECT id, format, path, created_at FROM reports "
                "ORDER BY id DESC LIMIT 200"
            ).fetchall()
        return [
            {
                "id": int(row["id"]),
                "format": row["format"],
                "filename": Path(row["path"]).name,
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def _create_report(self, body: dict[str, Any]) -> dict[str, Any]:
        program_id = _positive_int(body.get("program_id"), "program_id")
        report_format = body.get("format", "markdown")
        if report_format not in REPORT_FORMATS:
            raise ValueError("Report format must be json, markdown, or html")
        report_dir = self.server.settings.home / "reports"
        suffix = {"markdown": "md", "json": "json", "html": "html"}[report_format]
        path = report_dir / (
            f"ares-report-{program_id}-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-"
            f"{uuid4().hex[:8]}.{suffix}"
        )
        saved = ReportGenerator(self.server.storage).save(
            program_id, report_format, path
        )
        with self.server.storage.connect() as connection:
            row = connection.execute(
                "SELECT id, format, path, created_at FROM reports WHERE path=?",
                (str(saved),),
            ).fetchone()
        digest = hashlib.sha256(saved.read_bytes()).hexdigest()
        return {
            "id": int(row["id"]),
            "format": row["format"],
            "filename": saved.name,
            "created_at": row["created_at"],
            "sha256": digest,
        }

    def _report_content(self, report_id: int) -> dict[str, Any]:
        with self.server.storage.connect() as connection:
            row = connection.execute(
                "SELECT format, path, created_at FROM reports WHERE id=?",
                (report_id,),
            ).fetchone()
        if row is None:
            raise ValueError("Unknown report id")
        report_root = (self.server.settings.home / "reports").resolve()
        path = Path(row["path"]).resolve()
        if not path.is_relative_to(report_root) or not path.is_file():
            raise ValueError("Report is not available in the local report directory")
        if path.stat().st_size > MAX_REPORT_BYTES:
            raise ValueError("Report exceeds the UI preview size limit")
        content = path.read_text(encoding="utf-8")
        return {
            "id": report_id,
            "format": row["format"],
            "filename": path.name,
            "created_at": row["created_at"],
            "content": content,
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
        }

    def _authorize_program(self, program_id: int, body: dict[str, Any]) -> dict[str, Any]:
        policy_reviewed = body.get("policy_reviewed")
        invitation_verified = body.get("invitation_verified", False)
        active_allowed = body.get("active_allowed", False)
        note = body.get("note")
        if not isinstance(policy_reviewed, bool):
            raise ValueError("Policy review confirmation is required")
        if not isinstance(invitation_verified, bool) or not isinstance(active_allowed, bool):
            raise ValueError("Authorization attestations must be boolean")
        if not isinstance(note, str):
            raise ValueError("A review note is required")
        fingerprint = ScopeManager(self.server.storage).authorize_program(
            program_id,
            policy_reviewed=policy_reviewed,
            invitation_verified=invitation_verified,
            active_allowed=active_allowed,
            note=note,
        )
        return {"program_id": program_id, "scope_fingerprint": fingerprint}


def create_server(
    settings: Settings,
    storage: Storage,
    logger: logging.Logger,
    *,
    port: int = 0,
) -> AresUIServer:
    if not 0 <= port <= 65535:
        raise ValueError("Port must be between 0 and 65535")
    return AresUIServer(("127.0.0.1", port), settings, storage, logger)


def run_ui(
    settings: Settings,
    storage: Storage,
    logger: logging.Logger,
    *,
    port: int = 8765,
) -> int:
    server = create_server(settings, storage, logger, port=port)
    address = f"http://127.0.0.1:{server.server_port}/"
    launch_address = (
        f"{address}?launch={urllib.parse.quote(server.launch_token, safe='')}"
    )
    print(f"ARES local UI: {address}")
    logger.info("ARES local UI listening on 127.0.0.1:%s", server.server_port)
    try:
        opened = webbrowser.open(launch_address)
        if not opened:
            print(f"Open this one-time local link in your browser: {launch_address}")
        server.serve_forever()
    except KeyboardInterrupt:
        logger.info("ARES local UI stopped")
    finally:
        server.server_close()
    return 0


def _query_value(query: dict[str, list[str]], key: str) -> str:
    values = query.get(key, [])
    if len(values) > 1:
        raise ValueError(f"Only one {key} value is allowed")
    return values[0] if values else ""


def _count(connection: sqlite3.Connection, table: str) -> int:
    if table not in {
        "analysis_run_snapshots",
        "intelligence_matches",
        "knowledge_documents",
        "learning_experiences",
        "learning_feedback",
        "programs",
        "reports",
        "workflow_runs",
    }:
        raise ValueError(f"Unsupported count table: {table}")
    return int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])


def _schema_version(storage: Storage) -> int:
    with storage.connect() as connection:
        return int(connection.execute("PRAGMA user_version").fetchone()[0])


def _validate_ollama_url(value: str) -> str:
    try:
        parsed = urlsplit(value.strip())
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Ollama URL must be a valid loopback HTTP(S) URL") from exc
    if (
        parsed.scheme not in {"http", "https"}
        or not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise ValueError("Ollama URL must be a valid loopback HTTP(S) URL")
    try:
        is_loopback = ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        is_loopback = hostname.casefold() == "localhost"
    if not is_loopback:
        raise ValueError("Ollama URL must use localhost or a loopback IP address")
    return value.strip().rstrip("/")


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field} must be a positive integer")
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must be a positive integer") from exc
    if result < 1:
        raise ValueError(f"{field} must be a positive integer")
    return result


def _json_default(value: object) -> object:
    if isinstance(value, (datetime, Path)):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


_UI_DIR = Path(__file__).parent
