"""The Azure storage code on Azurite: `npx azurite --inMemoryPersistence` (CI starts it)."""

from __future__ import annotations

import json
import socket
import uuid

import pytest
from azure.data.tables import TableServiceClient
from azure.storage.blob import BlobServiceClient
from azure.storage.queue import QueueClient

from accessflow.storage import BlobAudit, BlobMailbox, QueueTimers, TableState, iso

ACCOUNT = "devstoreaccount1"
KEY = "Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw=="  # Azurite's published development key
CONN = f"DefaultEndpointsProtocol=http;AccountName={ACCOUNT};AccountKey={KEY};BlobEndpoint=http://127.0.0.1:10000/{ACCOUNT};QueueEndpoint=http://127.0.0.1:10001/{ACCOUNT};TableEndpoint=http://127.0.0.1:10002/{ACCOUNT};"


def azurite_up() -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", 10000)) == 0


pytestmark = pytest.mark.skipif(not azurite_up(), reason="Azurite isn't running")


@pytest.fixture
def name() -> str:
    return "t" + uuid.uuid4().hex[:12]


def test_timers_are_hidden_until_due(name) -> None:
    q = QueueClient.from_connection_string(CONN, name)
    q.create_queue()
    timers = QueueTimers(q)
    timers.set("E1", 1000.0, 1000.0, "now")
    timers.set("E2", 99_999_999.0, 1000.0, "far")  # capped at 7 days
    visible = [json.loads(m.content) for m in q.receive_messages()]
    assert visible == [{"worker": "E1", "due": 1000.0, "reason": "now"}]
    assert q.get_queue_properties().approximate_message_count == 2


def test_state_rows(name) -> None:
    table = TableServiceClient.from_connection_string(CONN).create_table(name)
    state = TableState(table)
    assert state.get("sweep") == {}
    state.put("sweep", {"at": 5.0})
    state.put("sweep", {"at": 6.0})
    assert state.get("sweep") == {"at": 6.0}


def test_the_audit_trail_only_grows(name) -> None:
    blobs = BlobServiceClient.from_connection_string(CONN)
    blobs.create_container(name)
    uploaded = []

    class Ingest:
        def upload(self, rule_id, stream_name, logs):
            uploaded.append((rule_id, stream_name, logs))

    audit = BlobAudit(blobs, name, Ingest(), "dcr-1")
    audit.write({"TimeGenerated": 1_800_000_000.0, "WorkerId": "E1", "Action": "disable", "Reason": "timer"})
    audit.write({"TimeGenerated": 1_800_000_060.0, "WorkerId": "E1", "Action": "leaver-done", "Reason": "timer", "LeftAt": 1_799_999_990.0, "OutlivedSeconds": 70.0})
    day = iso(1_800_000_000.0)[:10]
    rows = audit.read(day)
    assert [r["Action"] for r in rows] == ["disable", "leaver-done"] and rows[1]["LeftAt"].endswith("Z")
    assert uploaded[0][:2] == ("dcr-1", "Custom-AccessFlow") and len(uploaded) == 2
    assert blobs.get_blob_client(name, f"{day}.jsonl").get_blob_properties().blob_type == "AppendBlob"
    BlobAudit(blobs, name).write({"TimeGenerated": 1_800_000_120.0, "WorkerId": "E2", "Action": "enable", "Reason": "timer"})  # no ingestion configured
    assert len(audit.read(day)) == 3


def test_the_outbox(name) -> None:
    blobs = BlobServiceClient.from_connection_string(CONN)
    blobs.create_container(name)
    BlobMailbox(blobs, name).send("e1@personal.example.com", "Your first day", "Open the link")
    (blob,) = list(blobs.get_container_client(name).list_blobs())
    assert json.loads(blobs.get_blob_client(name, blob.name).download_blob().readall())["to"] == "e1@personal.example.com"
