"""Where the workflows keep things, as interfaces with an in-memory version (the simulated year, the tests).
The Azure versions are in accessflow/storage.py: a queue for timers, a table for state, append blobs and the
Logs Ingestion API for the audit trail, and a blob outbox for mail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


class Timers(Protocol):
    def set(self, worker: str, due: float, now: float, reason: str) -> None: ...


class State(Protocol):
    def get(self, key: str) -> dict[str, Any]: ...
    def put(self, key: str, value: dict[str, Any]) -> None: ...


class Audit(Protocol):
    def write(self, record: dict[str, Any]) -> None: ...


class Mailbox(Protocol):
    def send(self, to: str, subject: str, body: str) -> None: ...


@dataclass
class MemoryTimers:
    """A timer is a queue message hidden until it's due: at most 7 days ahead."""

    pending: list[tuple[float, str, str]] = field(default_factory=list)  # (due, worker, reason)
    max_s: float = 7 * 86400

    def set(self, worker: str, due: float, now: float, reason: str) -> None:
        self.pending.append((min(due, now + self.max_s), worker, reason))

    def take(self, until: float) -> list[tuple[float, str, str]]:
        due = sorted(t for t in self.pending if t[0] <= until)
        self.pending = [t for t in self.pending if t[0] > until]
        return due


@dataclass
class MemoryState:
    rows: dict[str, dict[str, Any]] = field(default_factory=dict)

    def get(self, key: str) -> dict[str, Any]:
        return dict(self.rows.get(key, {}))

    def put(self, key: str, value: dict[str, Any]) -> None:
        self.rows[key] = dict(value)


@dataclass
class MemoryAudit:
    records: list[dict[str, Any]] = field(default_factory=list)

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(dict(record))


@dataclass
class MemoryMailbox:
    sent: list[dict[str, str]] = field(default_factory=list)

    def send(self, to: str, subject: str, body: str) -> None:
        self.sent.append({"to": to, "subject": subject, "body": body})
