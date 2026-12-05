"""Regression tests for the read-only HackerOne and Intigriti researcher APIs."""

import base64
import io
import json
import urllib.error
from email.message import Message
from unittest.mock import patch

import pytest

from ares.discovery.researcher_apis import (
    HackerOneResearcherAPI,
    IntigritiResearcherAPI,
    ResearcherAPIError,
)


class Response:
    status = 200

    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def read(self, size=-1):
        return self.payload[:size]


def h1_program(handle="acme"):
    return {
        "id": "42",
        "type": "program",
        "attributes": {
            "handle": handle,
            "name": "Acme",
            "state": "public_mode",
            "submission_state": "open",
            "policy": "Follow the program rules",
            "url": f"https://hackerone.com/{handle}",
        },
    }


def test_hackerone_uses_basic_auth_and_reads_programs():
    payload = {"data": [h1_program()], "links": {"next": None}}
    opener = type("Opener", (), {"open": lambda self, request, timeout: Response(payload)})()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        records = HackerOneResearcherAPI("researcher", "secret").list_programs(limit=1)
    assert records[0]["attributes"]["handle"] == "acme"


def test_hackerone_paginates_programs():
    pages = [
        {"data": [h1_program("one")], "links": {"next": "present"}},
        {"data": [h1_program("two")], "links": {"next": None}},
    ]

    class Opener:
        def __init__(self):
            self.requests = []

        def open(self, request, timeout):
            self.requests.append(request)
            return Response(pages[len(self.requests) - 1])

    opener = Opener()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        records = HackerOneResearcherAPI("researcher", "secret").list_programs(limit=2)
    assert [item["attributes"]["handle"] for item in records] == ["one", "two"]
    assert len(opener.requests) == 2
    assert "page%5Bnumber%5D=2" in opener.requests[1].full_url


def test_hackerone_sends_basic_auth_header():
    payload = {"data": [], "links": {"next": None}}
    seen = {}

    class Opener:
        def open(self, request, timeout):
            seen["authorization"] = request.get_header("Authorization")
            seen["method"] = request.get_method()
            return Response(payload)

    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=Opener()):
        HackerOneResearcherAPI("researcher", "secret").list_programs(limit=1)
    assert seen == {
        "authorization": "Basic " + base64.b64encode(b"researcher:secret").decode("ascii"),
        "method": "GET",
    }


def test_hackerone_reads_structured_scope_and_preserves_flags():
    payload = {
        "data": [
            {"id": "1", "attributes": {"asset_identifier": "app.example.com", "eligible_for_submission": True}},
            {"id": "2", "attributes": {"asset_identifier": "admin.example.com", "eligible_for_submission": False}},
        ],
        "links": {"next": None},
    }
    opener = type("Opener", (), {"open": lambda self, request, timeout: Response(payload)})()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        records = HackerOneResearcherAPI("researcher", "secret").get_structured_scopes("acme")
    assert [item["attributes"]["eligible_for_submission"] for item in records] == [True, False]


@pytest.mark.parametrize("limit", [0, -1, 501, True, "20"])
def test_hackerone_rejects_invalid_program_limits(limit):
    with pytest.raises(ValueError):
        HackerOneResearcherAPI("researcher", "secret").list_programs(limit=limit)


def test_hackerone_rejects_invalid_handles_before_network():
    with pytest.raises(ValueError):
        HackerOneResearcherAPI("researcher", "secret").get_structured_scopes("bad/handle")


def test_intigriti_uses_bearer_auth_and_offset_pagination():
    pages = [
        {"records": [{"id": "one", "name": "One"}], "maxCount": 2},
        {"records": [{"id": "two", "name": "Two"}], "maxCount": 2},
    ]

    class Opener:
        def __init__(self):
            self.requests = []

        def open(self, request, timeout):
            self.requests.append(request)
            return Response(pages[len(self.requests) - 1])

    opener = Opener()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        records = IntigritiResearcherAPI("secret").list_programs(limit=2)
    assert [item["id"] for item in records] == ["one", "two"]
    assert len(opener.requests) == 2
    assert "offset=1" in opener.requests[1].full_url
    assert opener.requests[0].get_header("Authorization") == "Bearer secret"


def test_intigriti_supports_data_envelope_and_program_detail():
    payloads = [
        {"data": {"id": "id/with space", "handle": "acme"}},
        {"records": [{"endpoint": "app.example.com", "outOfScope": False}]},
    ]
    class Opener:
        def __init__(self):
            self.requests = []
        def open(self, request, timeout):
            self.requests.append(request)
            return Response(payloads[len(self.requests) - 1])
    opener = Opener()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        client = IntigritiResearcherAPI("secret")
        detail = client.get_program("id/with space")
        domains = client.get_domains("id/with space", "version-1")
    assert detail["data"]["id"] == "id/with space"
    assert domains[0]["endpoint"] == "app.example.com"
    assert "%2F" in opener.requests[0].full_url


def test_intigriti_rejects_invalid_limits_and_empty_tokens():
    with pytest.raises(ValueError):
        IntigritiResearcherAPI("")
    with pytest.raises(ValueError):
        IntigritiResearcherAPI("secret").list_programs(limit=501)


def test_clients_do_not_follow_redirects_or_send_credentials_to_untrusted_hosts():
    payload = {"data": [], "links": {"next": None}}
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener") as build:
        client = HackerOneResearcherAPI("researcher", "secret")
        with pytest.raises(ResearcherAPIError, match="untrusted"):
            client._get(
                "https://attacker.example/collect",
                headers=client._headers,
            )
        assert not build.called


def test_rate_limit_retries_are_bounded_and_retry_after_is_honored():
    payload = {"records": [], "maxCount": 0}
    calls = {"count": 0}
    headers = Message()
    headers["Retry-After"] = "0"

    class Opener:
        def open(self, request, timeout):
            calls["count"] += 1
            if calls["count"] <= 3:
                raise urllib.error.HTTPError(
                    request.full_url, 429, "Too Many Requests", headers, io.BytesIO(b"secret")
                )
            return Response(payload)

    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=Opener()), patch(
        "ares.discovery.researcher_apis.time.sleep"
    ) as sleep:
        with pytest.raises(ResearcherAPIError, match="429"):
            IntigritiResearcherAPI("secret").list_programs(limit=1)
    assert calls["count"] == 3
    assert sleep.call_count == 2


def test_api_errors_never_echo_credentials_or_response_body():
    error = urllib.error.HTTPError(
        "https://api.intigriti.com/external/researcher/v1/programs",
        401, "Unauthorized", {}, io.BytesIO(b"secret-token-in-response"),
    )
    opener = type("Opener", (), {"open": lambda self, request, timeout: (_ for _ in ()).throw(error)})()
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=opener):
        with pytest.raises(ResearcherAPIError) as caught:
            IntigritiResearcherAPI("secret-token").list_programs(limit=1)
    assert "secret-token" not in str(caught.value)
    assert "secret-token-in-response" not in str(caught.value)


def test_hackerone_structured_scope_requests_respect_documented_rate_limit():
    pages = [
        {"data": [{"attributes": {"asset_identifier": "one.example", "eligible_for_submission": True}}],
         "links": {"next": "present"}},
        {"data": [{"attributes": {"asset_identifier": "two.example", "eligible_for_submission": True}}],
         "links": {"next": None}},
    ]
    class Opener:
        def __init__(self):
            self.calls = 0
        def open(self, request, timeout):
            payload = pages[self.calls]
            self.calls += 1
            return Response(payload)
    with patch("ares.discovery.researcher_apis.urllib.request.build_opener", return_value=Opener()), patch(
        "ares.discovery.researcher_apis.time.monotonic", side_effect=[10.0, 10.0, 10.0, 10.0]
    ), patch("ares.discovery.researcher_apis.time.sleep") as sleep:
        records = HackerOneResearcherAPI("researcher", "secret").get_structured_scopes("acme")
    assert len(records) == 2
    sleep.assert_called_once_with(1.2)
