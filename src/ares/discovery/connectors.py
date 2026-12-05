from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from .models import FeedResult, FeedValidationError, parse_feed


MAX_FEED_BYTES = 10 * 1024 * 1024


class ProgramConnector(Protocol):
    name: str
    enabled: bool
    reason: str

    def discover(self) -> FeedResult: ...


class ConnectorDisabledError(RuntimeError):
    """Raised when a source cannot be accessed under the current policy."""


class DisabledPlatformConnector:
    """A fail-closed fallback until the user explicitly activates an API source."""

    name: str

    def __init__(self, reason: str, documentation_url: str) -> None:
        self.reason = f"{reason} Documentation: {documentation_url}"
        self.enabled = False

    def discover(self) -> FeedResult:
        raise ConnectorDisabledError(f"{self.name} connector is disabled: {self.reason}")


class HackerOneConnector(DisabledPlatformConnector):
    name = "hackerone"

    def __init__(self) -> None:
        super().__init__(
            "Authenticated read-only synchronization is available through "
            "'ares programs api-sync hackerone'. This disabled fallback is retained "
            "until the researcher credentials are explicitly configured.",
            "https://api.hackerone.com/getting-started-hacker-api/",
        )


class BugcrowdConnector(DisabledPlatformConnector):
    name = "bugcrowd"

    def __init__(self) -> None:
        super().__init__(
            "Authenticated read-only synchronization is available through "
            "'ares programs api-sync bugcrowd'. The connector imports published "
            "scope data but never starts reconnaissance. It requires a researcher "
            "token and verified identity.",
            "https://docs.bugcrowd.com/hacker-api/getting-started/",
        )


class IntigritiConnector(DisabledPlatformConnector):
    name = "intigriti"

    def __init__(self) -> None:
        super().__init__(
            "Authenticated read-only synchronization is available through "
            "'ares programs api-sync intigriti'. The Researcher API v1 is beta; "
            "this disabled fallback requires explicit credential setup.",
            "https://kb.intigriti.com/en/articles/8529303-intigriti-researcher-api",
        )


class LocalJsonConnector:
    name = "independent-json"
    enabled = True
    reason = "Reads a user-selected local JSON feed; it makes no network requests."

    def __init__(self, path: Path, source_name: str | None = None) -> None:
        self.path = path.expanduser().resolve()
        self.source_name = source_name or self.path.stem

    def discover(self, content: bytes | None = None) -> FeedResult:
        if not self.path.is_file():
            raise FileNotFoundError(f"Program feed not found: {self.path}")
        if content is None and self.path.stat().st_size > MAX_FEED_BYTES:
            raise FeedValidationError(
                f"Feed exceeds the {MAX_FEED_BYTES}-byte size limit"
            )
        raw = content if content is not None else self.path.read_bytes()
        if len(raw) > MAX_FEED_BYTES:
            raise FeedValidationError(
                f"Feed exceeds the {MAX_FEED_BYTES}-byte size limit"
            )
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise FeedValidationError(f"Invalid JSON feed: {exc}") from exc
        return parse_feed(
            payload,
            source_name=self.source_name,
            provenance=str(self.path),
        )


def platform_connectors() -> tuple[ProgramConnector, ...]:
    return (
        HackerOneConnector(),
        BugcrowdConnector(),
        IntigritiConnector(),
    )
