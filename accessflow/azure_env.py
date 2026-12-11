"""Wiring for Azure: everything built from app settings, signed in with the app's managed identity.

| Setting | What |
|---|---|
| ACCESSFLOW_STORAGE | the storage account's name (queues, table, audit and outbox containers) |
| ACCESSFLOW_HR_URL, ACCESSFLOW_HR_AUDIENCE | the HR API, and the audience its App Service authentication expects |
| ACCESSFLOW_ADMIN_UNIT, ACCESSFLOW_UPN_DOMAIN | where accounts are made, and their sign-in domain |
| ACCESSFLOW_DCE, ACCESSFLOW_DCR | the Logs Ingestion endpoint and rule for AccessFlow_CL |
| ACCESSFLOW_LINK_KEY | the onboarding links' signing key (a Key Vault reference) |
| ACCESSFLOW_BASE_URL | the onboarding page's address |
| ACCESSFLOW_VID_AUTHORITY, ACCESSFLOW_VID_CONTRACT, ACCESSFLOW_VID_ISSUERS, ACCESSFLOW_VID_CALLBACK_KEY | Verified ID |
| ACCESSFLOW_YEAR, ACCESSFLOW_SEED, ACCESSFLOW_REPLAY_BEGAN, ACCESSFLOW_REPLAY_SPEED | the HR system's replay |
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from accessflow.company import Company, load
from accessflow.hr.api import Replay
from accessflow.hr.people import at

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
VID_SCOPE = "3db474b9-6a0c-4840-96ac-1fceb342124f/.default"  # Verified ID's request service


class Missing(KeyError):
    pass


@dataclass(frozen=True)
class Settings:
    env: Mapping[str, str]

    def __getitem__(self, key: str) -> str:
        value = self.env.get(f"ACCESSFLOW_{key}")
        if not value:
            raise Missing(f"app setting ACCESSFLOW_{key} is missing")
        return value

    def get(self, key: str, default: str) -> str:
        return self.env.get(f"ACCESSFLOW_{key}") or default

    def replay(self) -> Replay:
        year = int(self.get("YEAR", "2027"))
        return Replay(at(year, 1, 1, 0), float(self["REPLAY_BEGAN"]), float(self.get("REPLAY_SPEED", "1")))


class TokenAuth(httpx.Auth):
    """A bearer token from the managed identity, refreshed as it nears expiry."""

    def __init__(self, credential: Any, scope: str) -> None:
        self.credential, self.scope, self.token = credential, scope, None

    def auth_flow(self, request: httpx.Request):  # type: ignore[no-untyped-def]
        if self.token is None or self.token.expires_on - 300 < time.time():
            self.token = self.credential.get_token(self.scope)
        request.headers["Authorization"] = f"Bearer {self.token.token}"
        yield request


def workflows(env: Mapping[str, str] | None = None, credential: Any = None) -> dict[str, Any]:  # pragma: no cover - needs Azure; the parts are tested
    from azure.data.tables import TableClient
    from azure.identity import DefaultAzureCredential
    from azure.monitor.ingestion import LogsIngestionClient
    from azure.storage.blob import BlobServiceClient
    from azure.storage.queue import QueueClient

    from accessflow.engine.graph import Graph
    from accessflow.engine.onboarding import Onboarding
    from accessflow.engine.verifiedid import VerifiedID
    from accessflow.engine.workflows import Workflows
    from accessflow.hr.api import HRClient
    from accessflow.storage import BlobAudit, BlobMailbox, QueueTimers, TableState

    s = Settings(env or os.environ)
    cred = credential or DefaultAzureCredential()
    account = s["STORAGE"]
    blobs = BlobServiceClient(f"https://{account}.blob.core.windows.net", credential=cred)
    state = TableState(TableClient(f"https://{account}.table.core.windows.net", "state", credential=cred))
    timers = QueueTimers(QueueClient(f"https://{account}.queue.core.windows.net", "timers", credential=cred))
    audit = BlobAudit(blobs, "audit", LogsIngestionClient(s["DCE"], credential=cred), s["DCR"])
    mailbox = BlobMailbox(blobs)
    company: Company = load()
    replay = s.replay()
    clock = lambda: replay.now(time.time())  # noqa: E731
    graph = Graph(httpx.Client(auth=TokenAuth(cred, GRAPH_SCOPE), timeout=30), s["ADMIN_UNIT"], s["UPN_DOMAIN"])
    hr = HRClient(httpx.Client(base_url=s["HR_URL"], auth=TokenAuth(cred, f"{s['HR_AUDIENCE']}/.default"), timeout=30))
    vid = VerifiedID(
        httpx.Client(auth=TokenAuth(cred, VID_SCOPE), timeout=30),
        s["VID_AUTHORITY"],
        s["VID_CONTRACT"],
        s["VID_ISSUERS"].split(","),
        f"{s['BASE_URL']}/api/verifiedid",
        s["VID_CALLBACK_KEY"],
    )
    onboarding = Onboarding(s["LINK_KEY"].encode(), s["BASE_URL"], vid, graph, state, audit, mailbox, hr.record, clock)
    wf = Workflows(company, hr, graph, timers, state, audit, mailbox, clock, onboarding.link, vid.revoke)
    return {"workflows": wf, "onboarding": onboarding, "callback_key": s["VID_CALLBACK_KEY"], "clock": clock}
