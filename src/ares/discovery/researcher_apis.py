from __future__ import annotations

import json
import math
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any


MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_PROGRAMS = 500
PAGE_SIZE = 100


class ResearcherAPIError(RuntimeError):
    """Raised when a read-only researcher API request fails."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _trusted_url(value: str, host: str) -> bool:
    try:
        parsed = urllib.parse.urlsplit(value)
        return (
            parsed.scheme == "https"
            and parsed.hostname == host
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
        )
    except ValueError:
        return False


def _retry_delay(value: str | None) -> float:
    if value:
        try:
            delay = float(value)
        except (TypeError, ValueError):
            try:
                retry_at = parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=timezone.utc)
                delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
            except (TypeError, ValueError, OverflowError):
                delay = 1.0
    else:
        delay = 1.0
    if not math.isfinite(delay) or delay < 0:
        delay = 1.0
    return min(max(delay, 1.0), 120.0)


class _ReadOnlyClient:
    host: str
    user_agent: str

    def __init__(self, *, timeout: float = 15.0) -> None:
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
            or timeout > 60
        ):
            raise ValueError("API timeout must be a finite number between 0 and 60 seconds")
        self.timeout = float(timeout)

    def _get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        params: dict[str, object] | None = None,
        retries: int = 0,
    ) -> dict[str, Any]:
        if not _trusted_url(url, self.host):
            raise ResearcherAPIError("Refusing to send credentials to an untrusted API host")
        if params:
            query = urllib.parse.urlencode(params)
            url = f"{url}{'&' if '?' in url else '?'}{query}"
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "User-Agent": self.user_agent,
                **headers,
            },
            method="GET",
        )
        opener = urllib.request.build_opener(_NoRedirectHandler())
        try:
            with opener.open(request, timeout=self.timeout) as response:
                if response.status != 200:
                    raise ResearcherAPIError(f"Researcher API returned HTTP {response.status}")
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            if exc.code == 429 and retries < 2:
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                time.sleep(_retry_delay(retry_after))
                return self._get(
                    url.split("?", 1)[0],
                    headers=headers,
                    params=params,
                    retries=retries + 1,
                )
            raise ResearcherAPIError(
                f"Researcher API request failed with HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise ResearcherAPIError(
                f"Researcher API is unreachable: {type(exc).__name__}"
            ) from exc
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ResearcherAPIError("Researcher API response exceeded the size limit")
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ResearcherAPIError("Researcher API returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise ResearcherAPIError("Researcher API returned an invalid response")
        return payload


class HackerOneResearcherAPI(_ReadOnlyClient):
    """Read-only HackerOne Hacker API client; credentials stay in memory."""

    host = "api.hackerone.com"
    user_agent = "ARES-Researcher-Discovery/1.0"
    base_url = "https://api.hackerone.com/v1/hackers"

    def __init__(self, username: str, token: str, *, timeout: float = 15.0) -> None:
        super().__init__(timeout=timeout)
        if not isinstance(username, str) or not username.strip():
            raise ValueError("A HackerOne API username is required")
        if not isinstance(token, str) or not token.strip():
            raise ValueError("A HackerOne API token is required")
        import base64

        encoded = base64.b64encode(
            f"{username.strip()}:{token.strip()}".encode("utf-8")
        ).decode("ascii")
        self._headers = {"Authorization": f"Basic {encoded}"}
        self._last_scope_request_at: float | None = None

    def _page(self, path: str, page: int) -> dict[str, Any]:
        return self._get(
            f"{self.base_url}/{path.lstrip('/')}",
            headers=self._headers,
            params={"page[number]": page, "page[size]": PAGE_SIZE},
        )

    def list_programs(self, *, limit: int = MAX_PROGRAMS) -> tuple[dict[str, Any], ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PROGRAMS:
            raise ValueError(f"Program limit must be between 1 and {MAX_PROGRAMS}")
        results: list[dict[str, Any]] = []
        page = 1
        while len(results) < limit:
            payload = self._page("programs", page)
            data = payload.get("data")
            if not isinstance(data, list):
                raise ResearcherAPIError("HackerOne returned an invalid programs schema")
            for item in data:
                if not isinstance(item, dict) or not isinstance(item.get("attributes"), dict):
                    raise ResearcherAPIError("HackerOne returned an invalid program record")
                results.append(item)
                if len(results) >= limit:
                    break
            links = payload.get("links")
            if not data or not isinstance(links, dict) or not links.get("next"):
                break
            page += 1
        return tuple(results)

    def get_structured_scopes(
        self, handle: str, *, limit: int = 10_000
    ) -> tuple[dict[str, Any], ...]:
        if not isinstance(handle, str) or not handle.strip() or len(handle) > 200:
            raise ValueError("HackerOne program handle is invalid")
        if any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in handle):
            raise ValueError("HackerOne program handle contains unsupported characters")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10_000:
            raise ValueError("Structured-scope limit must be between 1 and 10000")
        results: list[dict[str, Any]] = []
        page = 1
        while len(results) < limit:
            # HackerOne documents a stricter 50-request/minute limit for
            # structured scopes. Keep requests at or below that rate.
            now = time.monotonic()
            if self._last_scope_request_at is not None:
                wait = 1.2 - (now - self._last_scope_request_at)
                if wait > 0:
                    time.sleep(wait)
            self._last_scope_request_at = time.monotonic()
            payload = self._page(
                f"programs/{urllib.parse.quote(handle, safe='')}/structured_scopes",
                page,
            )
            data = payload.get("data")
            if not isinstance(data, list):
                raise ResearcherAPIError("HackerOne returned an invalid structured-scope schema")
            for item in data:
                if not isinstance(item, dict) or not isinstance(item.get("attributes"), dict):
                    raise ResearcherAPIError("HackerOne returned an invalid structured-scope record")
                results.append(item)
                if len(results) >= limit:
                    break
            links = payload.get("links")
            if not data or not isinstance(links, dict) or not links.get("next"):
                break
            page += 1
        return tuple(results)


class IntigritiResearcherAPI(_ReadOnlyClient):
    """Read-only Intigriti Researcher API v1 (beta) client."""

    host = "api.intigriti.com"
    user_agent = "ARES-Researcher-Discovery/1.0"
    base_url = "https://api.intigriti.com/external/researcher/v1"

    def __init__(self, token: str, *, timeout: float = 15.0) -> None:
        super().__init__(timeout=timeout)
        if not isinstance(token, str) or not token.strip():
            raise ValueError("An Intigriti researcher API token is required")
        self._headers = {"Authorization": f"Bearer {token.strip()}"}

    def _request(self, path: str, params: dict[str, object] | None = None) -> dict[str, Any]:
        return self._get(
            f"{self.base_url}/{path.lstrip('/')}",
            headers=self._headers,
            params=params,
        )

    @staticmethod
    def _records(payload: dict[str, Any], label: str) -> list[dict[str, Any]]:
        records = payload.get("records")
        if records is None:
            records = payload.get("data")
        if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
            raise ResearcherAPIError(f"Intigriti returned an invalid {label} schema")
        return records

    def list_programs(self, *, limit: int = MAX_PROGRAMS) -> tuple[dict[str, Any], ...]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= MAX_PROGRAMS:
            raise ValueError(f"Program limit must be between 1 and {MAX_PROGRAMS}")
        results: list[dict[str, Any]] = []
        offset = 0
        while len(results) < limit:
            page_size = min(PAGE_SIZE, limit - len(results))
            payload = self._request("programs", {"limit": page_size, "offset": offset})
            records = self._records(payload, "programs")
            results.extend(records[:page_size])
            max_count = payload.get("maxCount")
            if not records:
                break
            if isinstance(max_count, int):
                if offset + len(records) >= max_count:
                    break
            elif len(records) < page_size:
                break
            offset += len(records)
        return tuple(results[:limit])

    def get_program(self, program_id: str) -> dict[str, Any]:
        if not isinstance(program_id, str) or not program_id.strip() or len(program_id) > 200:
            raise ValueError("Intigriti program ID is invalid")
        return self._request(f"programs/{urllib.parse.quote(program_id, safe='')}")

    def get_domains(self, program_id: str, version_id: str) -> tuple[dict[str, Any], ...]:
        if not version_id or len(version_id) > 200:
            raise ValueError("Intigriti domain version ID is invalid")
        payload = self._request(
            f"programs/{urllib.parse.quote(program_id, safe='')}/domains/"
            f"{urllib.parse.quote(version_id, safe='')}"
        )
        return tuple(self._records(payload, "domains"))

    def get_rules_of_engagement(self, program_id: str, version_id: str) -> dict[str, Any]:
        if not version_id or len(version_id) > 200:
            raise ValueError("Intigriti rules version ID is invalid")
        return self._request(
            f"programs/{urllib.parse.quote(program_id, safe='')}/rules-of-engagements/"
            f"{urllib.parse.quote(version_id, safe='')}"
        )
