"""Tests for importing authorized researcher API data without granting permission."""

import json
from pathlib import Path
from types import SimpleNamespace

import ares.secrets
from ares.discovery.service import DiscoveryService
from ares.storage import Storage


def _storage(tmp_path: Path) -> Storage:
    storage = Storage(tmp_path / "ares.db")
    storage.migrate()
    return storage


def test_hackerone_sync_imports_scope_but_never_auto_authorizes(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ares.secrets, "SecretStore",
        lambda: SimpleNamespace(get=lambda key: {
            "researcher_api:hackerone:username": "researcher",
            "researcher_api:hackerone:token": "secret",
        }.get(key)),
    )

    class FakeAPI:
        def __init__(self, username, token):
            assert username == "researcher"
            assert token == "secret"

        def list_programs(self, *, limit):
            assert limit == 500
            return ({
                "id": "42",
                "attributes": {
                    "handle": "acme", "name": "Acme", "state": "public_mode",
                    "submission_state": "open", "policy": "Follow policy",
                    "url": "https://hackerone.com/acme",
                },
            },)

        def get_structured_scopes(self, handle):
            assert handle == "acme"
            return (
                {"attributes": {"asset_identifier": "app.example.com", "eligible_for_submission": True}},
                {"attributes": {"asset_identifier": "admin.example.com", "eligible_for_submission": False}},
            )

    monkeypatch.setattr("ares.discovery.researcher_apis.HackerOneResearcherAPI", FakeAPI)
    storage = _storage(tmp_path)
    discovery = DiscoveryService(storage)
    result = discovery.sync_hackerone()[0]

    assert result.status == "success"
    assert result.inserted == 1
    program = discovery.search_programs(platform="hackerone")[0]
    assert program["status"] == "active"
    assert program["visibility"] == "public"
    assert program["invitation_valid"] == 0
    assert json.loads(program["in_scope_json"]) == ["app.example.com"]
    assert json.loads(program["out_of_scope_json"]) == ["admin.example.com"]
    with storage.connect() as connection:
        approval = connection.execute(
            "SELECT COUNT(*) FROM program_authorizations WHERE program_id=?", (program["id"],)
        ).fetchone()[0]
    assert approval == 0


def test_hackerone_unrecognized_scope_fails_closed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ares.secrets, "SecretStore",
        lambda: SimpleNamespace(get=lambda key: "secret" if key.endswith(":token") else "researcher"),
    )

    class FakeAPI:
        def __init__(self, *_args):
            pass
        def list_programs(self, *, limit):
            return ({"id": "7", "attributes": {
                "handle": "unknown", "name": "Unknown", "submission_state": "open",
            }},)
        def get_structured_scopes(self, _handle):
            return ({"attributes": {"asset_identifier": "app.example.com"}},)

    monkeypatch.setattr("ares.discovery.researcher_apis.HackerOneResearcherAPI", FakeAPI)
    storage = _storage(tmp_path)
    discovery = DiscoveryService(storage)
    assert discovery.sync_hackerone()[0].status == "success"
    program = discovery.search_programs(platform="hackerone")[0]
    assert program["status"] == "scope_unavailable"
    assert json.loads(program["in_scope_json"]) == []
    with storage.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM scopes WHERE program_id=?", (program["id"],)
        ).fetchone()[0] == 0


def test_intigriti_sync_imports_domains_and_rules_metadata(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ares.secrets, "SecretStore",
        lambda: SimpleNamespace(get=lambda _key: "secret"),
    )

    class FakeAPI:
        def __init__(self, token):
            assert token == "secret"
        def list_programs(self, *, limit):
            return ({"id": "inti-1", "handle": "acme", "name": "Acme"},)
        def get_program(self, program_id):
            assert program_id == "inti-1"
            return {
                "id": "inti-1", "handle": "acme", "name": "Acme",
                "status": {"id": 1, "value": "Open"},
                "domainsVersionId": "domains-v2",
                "rulesOfEngagementVersionId": "rules-v3",
                "url": "https://app.intigriti.com/programs/acme/acme/detail",
            }
        def get_domains(self, program_id, version_id):
            assert (program_id, version_id) == ("inti-1", "domains-v2")
            return (
                {"endpoint": "app.example.com", "outOfScope": False},
                {"endpoint": "legacy.example.com", "outOfScope": True},
            )
        def get_rules_of_engagement(self, program_id, version_id):
            assert (program_id, version_id) == ("inti-1", "rules-v3")
            return {"description": "Use the required header"}

    monkeypatch.setattr("ares.discovery.researcher_apis.IntigritiResearcherAPI", FakeAPI)
    storage = _storage(tmp_path)
    discovery = DiscoveryService(storage)
    result = discovery.sync_intigriti()[0]

    assert result.status == "success"
    program = discovery.search_programs(platform="intigriti")[0]
    assert program["status"] == "active"
    assert program["visibility"] == "unknown"
    assert program["invitation_valid"] == 0
    assert json.loads(program["in_scope_json"]) == ["app.example.com"]
    assert json.loads(program["out_of_scope_json"]) == ["legacy.example.com"]
    metadata = json.loads(program["access_conditions"])
    assert metadata["rules_of_engagement"] == "Use the required header"
    assert metadata["scope_available"] is True


def test_intigriti_scope_without_explicit_inclusion_flag_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ares.secrets, "SecretStore",
        lambda: SimpleNamespace(get=lambda _key: "secret"),
    )

    class FakeAPI:
        def __init__(self, *_args):
            pass
        def list_programs(self, *, limit):
            return ({"id": "inti-2", "name": "Ambiguous"},)
        def get_program(self, _program_id):
            return {"id": "inti-2", "name": "Ambiguous", "status": "Open", "domainsVersionId": "v1"}
        def get_domains(self, *_args):
            return ({"endpoint": "app.example.com"},)

    monkeypatch.setattr("ares.discovery.researcher_apis.IntigritiResearcherAPI", FakeAPI)
    storage = _storage(tmp_path)
    discovery = DiscoveryService(storage)
    assert discovery.sync_intigriti()[0].status == "success"
    program = discovery.search_programs(platform="intigriti")[0]
    assert program["status"] == "scope_unavailable"
    assert json.loads(program["in_scope_json"]) == []
    with storage.connect() as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM scopes WHERE program_id=?", (program["id"],)
        ).fetchone()[0] == 0


def test_api_sync_registration_is_idempotent(monkeypatch, tmp_path):
    monkeypatch.setattr(
        ares.secrets, "SecretStore",
        lambda: SimpleNamespace(get=lambda _key: "secret"),
    )

    class FakeAPI:
        def __init__(self, *_args):
            pass
        def list_programs(self, *, limit):
            return ()

    monkeypatch.setattr("ares.discovery.researcher_apis.IntigritiResearcherAPI", FakeAPI)
    storage = _storage(tmp_path)
    discovery = DiscoveryService(storage)
    discovery.sync_intigriti()
    discovery.sync_intigriti()
    sources = [row for row in discovery.list_sources() if row["source_type"] == "intigriti-api"]
    assert len(sources) == 1


def test_cli_accepts_all_researcher_platforms_for_credentials_preview_and_sync():
    from ares.cli import build_parser

    parser = build_parser()
    for platform in ("bugcrowd", "hackerone", "intigriti"):
        assert parser.parse_args(["credentials", "set", platform]).platform == platform
        preview = parser.parse_args(["programs", "api-preview", platform, "--limit", "25"])
        assert preview.platform == platform
        assert preview.limit == 25
        sync = parser.parse_args(["programs", "api-sync", platform])
        assert sync.platform == platform
