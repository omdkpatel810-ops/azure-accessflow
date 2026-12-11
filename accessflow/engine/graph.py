"""Microsoft Graph, as the workflows use it: retried when Graph says slow down, and calm about work already done.

- **Throttling** (429) and brief outages (503, 504) are retried after the Retry-After Graph sends, or with a
  growing wait, up to 6 tries.
- **Already done is done.** Adding a member who's already in the group, removing one who isn't, deleting an
  account that's gone: all count as success, so every step can be repeated.
- **A new account takes a few seconds to appear everywhere.** Steps on an account the run just made retry a
  "not found" a few times before believing it.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from typing import Any

import httpx

from accessflow.engine.plan import Account

GRAPH = "https://graph.microsoft.com/v1.0"
SELECT = "id,userPrincipalName,accountEnabled,displayName,givenName,surname,jobTitle,department,officeLocation,employeeId,employeeType"
ATTRIBUTES = ("displayName", "givenName", "surname", "jobTitle", "department", "officeLocation", "employeeId", "employeeType")


class GraphError(RuntimeError):
    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"Graph said {status}: {body[:300]}")
        self.status = status


class Graph:
    def __init__(self, client: httpx.Client, admin_unit: str, domain: str, sleep: Callable[[float], None] = time.sleep, tries: int = 6) -> None:
        self.http, self.admin_unit, self.domain, self.sleep, self.tries = client, admin_unit, domain, sleep, tries
        self.requests = 0
        self.retries = 0
        self._groups: dict[str, str] | None = None

    # --- the one place requests are made ------------------------------------------------------------------------

    def call(self, method: str, path: str, json: Any = None, ok: tuple[int, ...] = (), missing_retries: int = 0) -> Any:
        attempt, missing = 0, 0
        while True:
            self.requests += 1
            r = self.http.request(method, f"{GRAPH}{path}", json=json, headers={"ConsistencyLevel": "eventual"})
            if r.status_code < 300:
                return r.json() if r.content else None
            if r.status_code in ok or (r.status_code == 400 and 400 in ok and "already exist" in r.text):
                return None
            if r.status_code == 404 and missing < missing_retries:  # a new account not visible everywhere yet
                missing += 1
                self.retries += 1
                self.sleep(2.0)
                continue
            if r.status_code in (429, 503, 504) and attempt < self.tries - 1:
                attempt += 1
                self.retries += 1
                self.sleep(float(r.headers.get("Retry-After", 2**attempt)))
                continue
            raise GraphError(r.status_code, r.text)

    def pages(self, path: str) -> list[dict[str, Any]]:
        out, page = [], self.call("GET", path)
        out += page["value"]
        while page.get("@odata.nextLink"):
            page = self.call("GET", page["@odata.nextLink"].removeprefix(GRAPH))
            out += page["value"]
        return out

    # --- reading ------------------------------------------------------------------------------------------------

    def groups(self) -> dict[str, str]:
        """The app groups, by name: Terraform makes them, one per app role."""
        if self._groups is None:
            self._groups = {g["displayName"]: g["id"] for g in self.pages("/groups?$filter=startswith(displayName,'app-')&$select=id,displayName")}
        return self._groups

    def account(self, employee_id: str) -> Account | None:
        found = self.pages(f"/users?$filter=employeeId eq '{employee_id}'&$select={SELECT}&$expand=manager($select=employeeId)")
        if not found:
            return None
        u = found[0]
        names = {v: k for k, v in self.groups().items()}
        member_of = self.pages(f"/users/{u['id']}/memberOf/microsoft.graph.group?$select=id,displayName")
        passes = self.pages(f"/users/{u['id']}/authentication/temporaryAccessPassMethods")
        return Account(
            id=u["id"],
            upn=u["userPrincipalName"],
            enabled=bool(u["accountEnabled"]),
            groups=frozenset(names[g["id"]] for g in member_of if g["id"] in names),
            attributes={k: u.get(k) or "" for k in ATTRIBUTES},
            manager=(u.get("manager") or {}).get("employeeId"),
            has_passes=bool(passes),
        )

    def admin_unit_members(self) -> list[dict[str, Any]]:
        return self.pages(f"/directory/administrativeUnits/{self.admin_unit}/members/microsoft.graph.user?$select=id,employeeId,userPrincipalName")

    def free_upn(self, nickname: str) -> str:
        """nickname@domain, or with a number if taken, counting accounts deleted in the last 30 days."""
        taken = {u["userPrincipalName"].split("@")[0] for u in self.pages(f"/users?$filter=startswith(userPrincipalName,'{nickname}')&$select=userPrincipalName")}
        taken |= {
            u["userPrincipalName"].split("@")[0]
            for u in self.pages(f"/directory/deletedItems/microsoft.graph.user?$filter=startswith(userPrincipalName,'{nickname}')&$select=userPrincipalName")
        }
        n, candidate = 1, nickname
        while candidate in taken:
            n += 1
            candidate = f"{nickname}{n}"
        return f"{candidate}@{self.domain}"

    # --- writing ------------------------------------------------------------------------------------------------

    def create(self, attributes: dict[str, str], upn: str) -> str:
        """A new account inside the workflows' administrative unit: off, with no access, and a password nobody
        ever sees (Graph requires one; new hires sign in with a one-time pass and then go passwordless)."""
        body = {
            "@odata.type": "#microsoft.graph.user",
            "accountEnabled": False,
            "userPrincipalName": upn,
            "mailNickname": upn.split("@")[0],
            "passwordProfile": {"password": secrets.token_urlsafe(32) + "aA1!", "forceChangePasswordNextSignIn": False},
            **attributes,
        }
        return self.call("POST", f"/directory/administrativeUnits/{self.admin_unit}/members", body)["id"]

    def update(self, user: str, patch: dict[str, Any], fresh: bool = False) -> None:
        self.call("PATCH", f"/users/{user}", patch, missing_retries=3 if fresh else 0)

    def set_manager(self, user: str, manager_user: str | None, fresh: bool = False) -> None:
        if manager_user is None:
            self.call("DELETE", f"/users/{user}/manager/$ref", ok=(404,))
        else:
            self.call("PUT", f"/users/{user}/manager/$ref", {"@odata.id": f"{GRAPH}/users/{manager_user}"}, missing_retries=3 if fresh else 0)

    def add_member(self, group: str, user: str, fresh: bool = False) -> None:
        self.call("POST", f"/groups/{self.groups()[group]}/members/$ref", {"@odata.id": f"{GRAPH}/directoryObjects/{user}"}, ok=(400,), missing_retries=3 if fresh else 0)

    def remove_member(self, group: str, user: str) -> None:
        self.call("DELETE", f"/groups/{self.groups()[group]}/members/{user}/$ref", ok=(404,))

    def revoke_sessions(self, user: str) -> None:
        self.call("POST", f"/users/{user}/revokeSignInSessions")

    def delete_passes(self, user: str) -> None:
        for m in self.pages(f"/users/{user}/authentication/temporaryAccessPassMethods"):
            self.call("DELETE", f"/users/{user}/authentication/temporaryAccessPassMethods/{m['id']}", ok=(404,))

    def new_pass(self, user: str) -> str:
        """A Temporary Access Pass: one use, an hour. Returned to the caller only, never stored or logged."""
        return self.call("POST", f"/users/{user}/authentication/temporaryAccessPassMethods", {"isUsableOnce": True, "lifetimeInMinutes": 60})["temporaryAccessPass"]

    def delete(self, user: str) -> None:
        self.call("DELETE", f"/users/{user}", ok=(404,))
