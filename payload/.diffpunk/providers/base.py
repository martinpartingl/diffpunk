"""Core provider adapter data types and protocol (no internal adapter imports)."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


def extract_version_line(stdout: str, stderr: str, *, limit: int = 256) -> str:
    """Return a single clean printable version line, preferring stdout over stderr diagnostics."""
    for stream in (stdout, stderr):
        for raw_line in stream.splitlines():
            cleaned = ''.join(ch for ch in raw_line.strip() if ch.isprintable()).strip()
            if cleaned:
                return cleaned[:limit]
    return 'unknown'


@dataclass(frozen=True)
class ProviderInvocation:
    argv: list[str]
    stdin: str | None
    logged_argv: list[str]


@dataclass(frozen=True)
class ProviderResult:
    text: str
    reported_model: str | None
    usage: dict[str, Any] | None


class ProviderAdapter(Protocol):
    name: str
    executable: str
    supported_efforts: frozenset[str]

    def check_cli(self) -> str:
        ...

    def build_invocation(
        self,
        *,
        role: str,
        writable: bool,
        model: str | None,
        effort: str | None,
        prompt: str,
        answer_path: Path,
    ) -> ProviderInvocation:
        ...

    def parse_response(self, log_dir: Path) -> ProviderResult:
        ...

    def review_prompt_addendum(self, *, tests_verified_count: int | None) -> str:
        ...
