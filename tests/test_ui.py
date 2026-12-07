from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from ares.adaptive import AdaptiveService
from ares.config import NetworkMode, Settings
from ares.storage import Storage
from ares.ui.server import AresUIServer, create_server


@pytest.fixture
def ui_server(tmp_path: Path):
    settings = Settings(
        home=tmp_path,
        db_path=tmp_path / "data" / "ares.db",
        log_path=tmp_path / "logs" / "ares.log",
        backup_dir=tmp_path / "backups",
        ollama_url="http://127.0.0.1:1",
        ollama_model="qwen-test",
        ollama_embedding_model=None,
        network_mode=NetworkMode.OFFLINE,
    )
    storage = Storage(settings.db_path)
    storage.migrate()
    storage.set_setting("network_mode", "offline")
    server = create_server(
        settings,
        storage,
        logging.getLogger("test-ares-ui"),
        port=0,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _request(
    server: AresUIServer,
    path: str,
    *,
    method: str = "GET",
    body: dict | None = None,
    token: str | None = None,
    origin: str | None = None,
    host: str | None = None,
):
    headers = {}
    if token is not None:
        headers["X-ARES-Token"] = token
        headers["Cookie"] = f"ares_session={token}"
    if origin is not None:
        headers["Origin"] = origin
    if host is not None:
        headers["Host"] = host
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def test_ui_serves_local_bundle_and_requires_token_for_api(ui_server: AresUIServer):
    status, _, _ = _request(ui_server, "/")
    assert status == 403

    status, headers, page = _request(
        ui_server,
        f"/?launch={ui_server.launch_token}",
    )

    assert status == 200
    assert "HttpOnly" in headers["Set-Cookie"]
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert b"ares-api-token" in page
    assert b"CloudGuard Enterprise" not in page
    assert b"fonts.googleapis.com" not in page
    status, _, _ = _request(
        ui_server,
        f"/?launch={ui_server.launch_token}",
    )
    assert status == 403

    status, _, _ = _request(ui_server, "/api/state")
    assert status == 403

    status, _, body = _request(
        ui_server,
        "/api/state",
        token=ui_server.token,
    )
    assert status == 200
    state = json.loads(body)
    assert state["schema_version"] == 13
    assert state["network_mode"] == "offline"
    assert state["ollama"]["model"] == "qwen-test"


def test_ui_rejects_host_and_origin_spoofing(ui_server: AresUIServer):
    status, _, _ = _request(
        ui_server,
        "/api/state",
        token=ui_server.token,
        host="evil.example",
    )
    assert status == 403

    status, _, _ = _request(
        ui_server,
        "/api/network-mode",
        method="POST",
        body={"mode": "direct"},
        token=ui_server.token,
        origin="http://evil.example",
    )
    assert status == 403
    assert ui_server.storage.get_setting("network_mode") == "offline"


def test_ui_network_control_updates_existing_local_setting(ui_server: AresUIServer):
    status, _, body = _request(
        ui_server,
        "/api/network-mode",
        method="POST",
        body={"mode": "direct"},
        token=ui_server.token,
        origin=f"http://127.0.0.1:{ui_server.server_port}",
    )

    assert status == 200
    assert json.loads(body) == {"network_mode": "direct"}
    assert ui_server.storage.get_setting("network_mode") == "direct"


def test_ui_sync_requires_confirmation_and_direct_mode_for_researcher_apis(
    ui_server: AresUIServer,
):
    with ui_server.storage.connect() as connection:
        connection.execute(
            "INSERT INTO discovery_sources(name, source_type, source_uri, added_at) "
            "VALUES (?, ?, ?, ?)",
            (
                "HackerOne Researcher API",
                "hackerone-api",
                "hackerone-api://programs",
                "2026-01-01",
            ),
        )

    origin = f"http://127.0.0.1:{ui_server.server_port}"
    status, _, body = _request(
        ui_server,
        "/api/sync",
        method="POST",
        body={"confirm_external": False},
        token=ui_server.token,
        origin=origin,
    )
    assert status == 400
    assert "Confirm" in json.loads(body)["error"]

    status, _, body = _request(
        ui_server,
        "/api/sync",
        method="POST",
        body={"confirm_external": True},
        token=ui_server.token,
        origin=origin,
    )
    assert status == 400
    assert "direct" in json.loads(body)["error"]


def test_ui_programs_are_loaded_from_ares_storage(ui_server: AresUIServer):
    with ui_server.storage.connect() as connection:
        connection.execute(
            "INSERT INTO programs(name, platform, policy_url, status, visibility, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Local program",
                "independent",
                "https://policy.example.test",
                "active",
                "public",
                "2026-01-01",
                "2026-01-01",
            ),
        )

    status, _, body = _request(
        ui_server,
        "/api/programs",
        token=ui_server.token,
    )

    assert status == 200
    programs = json.loads(body)
    assert [program["name"] for program in programs] == ["Local program"]
    assert programs[0]["auth_status"] == "pending"


def test_ui_feed_import_then_sync_uses_discovery_service(ui_server: AresUIServer):
    feed = {
        "programs": [
            {
                "name": "Imported from local feed",
                "platform": "independent",
                "official_url": "https://policy.example.test",
                "in_scope": ["app.example.test"],
                "out_of_scope": [],
            }
        ]
    }
    status, _, body = _request(
        ui_server,
        "/api/feeds",
        method="POST",
        body={"name": "reviewed-feed.json", "content": json.dumps(feed)},
        token=ui_server.token,
        origin=f"http://127.0.0.1:{ui_server.server_port}",
    )
    assert status == 201
    assert json.loads(body)["program_count"] == 1

    status, _, body = _request(
        ui_server,
        "/api/sync",
        method="POST",
        body={"confirm_external": False},
        token=ui_server.token,
        origin=f"http://127.0.0.1:{ui_server.server_port}",
    )
    assert status == 200
    assert any(item["status"] == "success" for item in json.loads(body))

    status, _, body = _request(
        ui_server,
        "/api/programs",
        token=ui_server.token,
    )
    assert status == 200
    assert json.loads(body)[0]["name"] == "Imported from local feed"


def test_ui_human_attestation_and_local_report_use_ares_services(
    ui_server: AresUIServer,
):
    with ui_server.storage.connect() as connection:
        cursor = connection.execute(
            "INSERT INTO programs(name, platform, policy_url, status, visibility, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                "Reviewed program",
                "independent",
                "https://policy.example.test",
                "active",
                "public",
                "2026-01-01",
                "2026-01-01",
            ),
        )
        program_id = int(cursor.lastrowid)
        connection.execute(
            "INSERT INTO scopes(program_id, rule, rule_type, allowed, source, created_at) "
            "VALUES (?, ?, 'included', 1, 'test', '2026-01-01')",
            (program_id, "app.example.test"),
        )

    url_origin = f"http://127.0.0.1:{ui_server.server_port}"
    status, _, _ = _request(
        ui_server,
        f"/api/programs/{program_id}/authorize",
        method="POST",
        body={
            "policy_reviewed": True,
            "invitation_verified": False,
            "active_allowed": False,
            "note": "Policy reviewed by the local user",
        },
        token=ui_server.token,
        origin=url_origin,
    )
    assert status == 200

    status, _, body = _request(
        ui_server,
        "/api/programs",
        token=ui_server.token,
    )
    assert status == 200
    assert json.loads(body)[0]["auth_status"] == "authorized"

    status, _, body = _request(
        ui_server,
        "/api/reports",
        method="POST",
        body={"program_id": program_id, "format": "markdown"},
        token=ui_server.token,
        origin=url_origin,
    )
    assert status == 201
    report = json.loads(body)
    assert len(report["sha256"]) == 64

    status, _, body = _request(
        ui_server,
        f"/api/reports/{report['id']}",
        token=ui_server.token,
    )
    assert status == 200
    assert "Reviewed program" in json.loads(body)["content"]


def test_ui_dashboard_and_memory_read_real_local_data(ui_server: AresUIServer):
    adaptive = AdaptiveService(ui_server.storage)
    experience = adaptive.add_experience(
        "review_note",
        "A validated local observation",
        evidence={"source": "local test"},
        human_validated=True,
    )
    adaptive.add_experience(
        "review_note",
        "A separate unvalidated observation",
        human_validated=False,
    )

    status, _, body = _request(
        ui_server,
        "/api/dashboard",
        token=ui_server.token,
    )

    assert status == 200
    dashboard = json.loads(body)
    assert dashboard["counts"]["programs"] == 0
    assert len(dashboard["charts"]["days"]) == 14
    assert "system" in dashboard and "recent_activity" in dashboard

    status, _, body = _request(
        ui_server,
        "/api/memory?search=validated&validation=validated&type=review_note",
        token=ui_server.token,
    )

    assert status == 200
    memory = json.loads(body)
    assert [item["id"] for item in memory["experiences"]] == [experience["id"]]

    status, _, body = _request(
        ui_server,
        f"/api/memory/experiences/{experience['id']}",
        token=ui_server.token,
    )

    assert status == 200
    assert json.loads(body)["evidence"] == {"source": "local test"}

    status, _, body = _request(
        ui_server,
        "/api/settings",
        token=ui_server.token,
    )
    assert status == 200
    settings = json.loads(body)
    assert settings["system"]["database"]["status"] == "healthy"
    assert settings["ai"]["url"] == ui_server.settings.ollama_url


def test_ui_ollama_settings_reject_non_loopback_and_backup_requires_confirmation(
    ui_server: AresUIServer,
):
    origin = f"http://127.0.0.1:{ui_server.server_port}"
    status, _, body = _request(
        ui_server,
        "/api/settings",
        method="POST",
        body={
            "ollama_url": "http://example.com:11434",
            "ollama_model": "qwen-test",
        },
        token=ui_server.token,
        origin=origin,
    )

    assert status == 400
    assert "loopback" in json.loads(body)["error"]
    assert ui_server.storage.get_setting("ui.ollama_url") is None

    status, _, body = _request(
        ui_server,
        "/api/settings/backup",
        method="POST",
        body={"confirmed": False},
        token=ui_server.token,
        origin=origin,
    )
    assert status == 400

    status, _, body = _request(
        ui_server,
        "/api/settings/backup",
        method="POST",
        body={"confirmed": True},
        token=ui_server.token,
        origin=origin,
    )

    assert status == 201
    backup = json.loads(body)
    assert backup["name"].endswith(".sqlite3")
    assert (ui_server.settings.backup_dir / backup["name"]).is_file()


def test_initialize_loads_saved_ollama_settings_with_environment_priority(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
):
    from ares.cli import initialize

    home = tmp_path / "ares-home"
    monkeypatch.setenv("ARES_HOME", str(home))
    monkeypatch.delenv("ARES_OLLAMA_URL", raising=False)
    monkeypatch.delenv("ARES_OLLAMA_MODEL", raising=False)
    storage = Storage(home / "data" / "ares.db")
    storage.migrate()
    storage.set_setting("ui.ollama_url", "http://localhost:11435")
    storage.set_setting("ui.ollama_model", "saved-model")

    settings, initialized_storage, _ = initialize()
    assert settings.ollama_url == "http://localhost:11435"
    assert settings.ollama_model == "saved-model"

    monkeypatch.setenv("ARES_OLLAMA_URL", "http://127.0.0.1:11436")
    monkeypatch.setenv("ARES_OLLAMA_MODEL", "environment-model")
    settings, initialized_storage, _ = initialize()
    assert settings.ollama_url == "http://127.0.0.1:11436"
    assert settings.ollama_model == "environment-model"
