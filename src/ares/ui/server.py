from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import sqlite3
import threading
import urllib.parse
import webbrowser
from datetime import datetime, timezone
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

from ..ai import OllamaClient
from ..config import Settings
from ..discovery import DiscoveryService
from ..discovery.service import SyncAlreadyRunning
from ..discovery.models import FeedValidationError, parse_feed
from ..phase3.reports import REPORT_FORMATS, ReportGenerator
from ..phase3.scope import ScopeManager
from ..phase4.models import AnalysisStatus
from ..phase4.service import IntelligenceService
from ..storage import Storage
from ..workflows import WorkflowError, WorkflowService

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
            elif parsed.path == "/api/reports":
                self._send_json(200, self._reports())
            elif match := _REPORT_ID_PATH.fullmatch(parsed.path):
                try:
                    value = self._report_content(int(match[1]))
                except ValueError as exc:
                    raise _UIRequestError(404, str(exc)) from exc
                self._send_json(200, value)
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
