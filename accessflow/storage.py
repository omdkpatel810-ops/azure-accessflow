"""The workflows' storage in Azure, signed in with the app's managed identity (tested on Azurite).

| Store | Azure | What for |
|---|---|---|
| Timers | a queue message, hidden until it's due (at most 7 days) | each worker's next change |
| State | a table row per key | what the workflows remember: the sweep's watermark, onboarding, timers set |
| Audit | an append blob per day (the container is immutable) and AccessFlow_CL through the Logs Ingestion API | every step, and why |
| Mailbox | a blob per message in an outbox | onboarding links and notes to HR, for the mail service to send |
"""

from __future__ import annotations

import contextlib
import json
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from azure.core.exceptions import ResourceExistsError, ResourceNotFoundError
from azure.data.tables import TableClient, UpdateMode
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueClient

MAX_HIDDEN_S = 7 * 86400


class QueueTimers:
    def __init__(self, queue: QueueClient) -> None:
        self.queue = queue

    def set(self, worker: str, due: float, now: float, reason: str) -> None:
        hidden = int(max(0, min(due - now, MAX_HIDDEN_S)))
        self.queue.send_message(json.dumps({"worker": worker, "due": due, "reason": reason}), visibility_timeout=hidden, time_to_live=-1)


class TableState:
    def __init__(self, table: TableClient) -> None:
        self.table = table

    def get(self, key: str) -> dict[str, Any]:
        try:
            return json.loads(self.table.get_entity("state", key)["Value"])
        except ResourceNotFoundError:
            return {}

    def put(self, key: str, value: dict[str, Any]) -> None:
        self.table.upsert_entity({"PartitionKey": "state", "RowKey": key, "Value": json.dumps(value)}, mode=UpdateMode.REPLACE)


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).isoformat().replace("+00:00", "Z")


class BlobAudit:
    """Every record goes to the day's append blob (records can be added, never changed) and to Log Analytics."""

    def __init__(self, blobs: BlobServiceClient, container: str, ingest: Any = None, rule_id: str = "", stream: str = "Custom-AccessFlow") -> None:
        self.container = blobs.get_container_client(container)
        self.ingest, self.rule_id, self.stream = ingest, rule_id, stream

    def write(self, record: dict[str, Any]) -> None:
        row = {k: (iso(v) if k in ("TimeGenerated", "LeftAt", "DueAt") and isinstance(v, int | float) else v) for k, v in record.items()}
        blob = self.container.get_blob_client(f"{row['TimeGenerated'][:10]}.jsonl")
        with contextlib.suppress(ResourceExistsError):
            blob.create_append_blob(if_none_match="*")
        blob.append_block((json.dumps(row) + "\n").encode())
        if self.ingest is not None:
            self.ingest.upload(rule_id=self.rule_id, stream_name=self.stream, logs=[row])

    def read(self, day: str) -> list[dict[str, Any]]:
        data = self.container.get_blob_client(f"{day}.jsonl").download_blob().readall().decode()
        return [json.loads(line) for line in data.splitlines()]


class BlobMailbox:
    def __init__(self, blobs: BlobServiceClient, container: str = "outbox") -> None:
        self.container = blobs.get_container_client(container)

    def send(self, to: str, subject: str, body: str) -> None:
        name = f"{datetime.now(UTC):%Y-%m-%dT%H%M%S}-{uuid.uuid4().hex[:8]}.json"
        self.container.upload_blob(name, json.dumps({"to": to, "subject": subject, "body": body, "queued": time.time()}))
