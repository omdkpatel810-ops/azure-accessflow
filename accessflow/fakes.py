"""Stand-ins for Microsoft Graph and Verified ID, close enough that the real clients talk to them over HTTP
(through httpx's mock transport), on a virtual clock.

Graph's quirks are on purpose: 2% of requests are throttled (429 with Retry-After), a new account takes 4
seconds to be visible, every request takes a little time, and the workflows may only write to accounts in
their administrative unit. Every change and every sign-in is logged the way Entra ID logs it (AuditLogs,
SigninLogs, AADNonInteractiveUserSignInLogs), for the Sentinel rules.
"""

from __future__ import annotations

import json
import random
import re
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx

WORKFLOWS_APP = "8a3d2f61-4c1e-4b9a-9f7d-2e5c6b1a0d34"  # the workflows' identity, as the logs name it
REPLICATION_S = 4.0


class Clock:
    """Virtual time: advanced by the simulation, and by every Graph request and retry wait."""

    def __init__(self, now: float) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)


@dataclass
class User:
    id: str
    upn: str
    attributes: dict[str, str]
    enabled: bool = False
    created: float = 0.0
    manager: str | None = None
    in_unit: bool = True
    revoked_at: float = -1.0
    passes: list[str] = field(default_factory=list)


class FakeGraph:
    def __init__(self, clock: Clock, groups: list[str], admin_unit: str = "au-accessflow", seed: int = 7, throttle: float = 0.02) -> None:
        self.clock, self.admin_unit, self.rng, self.throttle = clock, admin_unit, random.Random(seed), throttle
        self.users: dict[str, User] = {}
        self.deleted: dict[str, float] = {}  # upn -> when
        self.groups: dict[str, dict[str, Any]] = {f"g-{i:03d}": {"name": g, "members": set()} for i, g in enumerate(groups)}
        self.audit: list[dict[str, Any]] = []
        self.signins: list[dict[str, Any]] = []
        self.requests = 0

    # --- the HTTP side ------------------------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        self.clock.advance(self.rng.uniform(0.05, 0.25))
        if self.rng.random() < self.throttle:
            return httpx.Response(429, headers={"Retry-After": str(self.rng.randint(1, 5))}, json={"error": {"code": "TooManyRequests"}})
        url = urlparse(str(request.url))
        path = unquote(url.path).removeprefix("/v1.0")
        self.path = path
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        body = json.loads(request.content) if request.content else None
        try:
            status, out = self.route(request.method, path, query, body)
        except KeyError:
            status, out = 404, {"error": {"code": "Request_ResourceNotFound"}}
        return httpx.Response(status, json=out) if out is not None else httpx.Response(status)

    def visible(self, uid: str) -> User:
        u = self.users[uid]
        if self.clock.now - u.created < REPLICATION_S:
            raise KeyError(uid)
        return u

    def route(self, method: str, path: str, q: dict[str, str], body: Any) -> tuple[int, Any]:
        f = q.get("$filter", "")
        if method == "GET" and path == "/groups":
            prefix = re.search(r"startswith\(displayName,'([^']*)'\)", f).group(1)  # type: ignore[union-attr]
            return 200, self.page([{"id": gid, "displayName": g["name"]} for gid, g in self.groups.items() if g["name"].startswith(prefix)], q)
        if method == "GET" and path == "/users":
            if m := re.search(r"employeeId eq '([^']*)'", f):
                found = [u for u in self.users.values() if u.attributes.get("employeeId") == m.group(1) and self.clock.now - u.created >= REPLICATION_S]
                return 200, self.page([self.user_json(u) for u in found], q)
            prefix = re.search(r"startswith\(userPrincipalName,'([^']*)'\)", f).group(1)  # type: ignore[union-attr]
            return 200, self.page([{"userPrincipalName": u.upn} for u in self.users.values() if u.upn.startswith(prefix)], q)
        if method == "GET" and path == "/directory/deletedItems/microsoft.graph.user":
            prefix = re.search(r"startswith\(userPrincipalName,'([^']*)'\)", f).group(1)  # type: ignore[union-attr]
            live = {upn for upn, at in self.deleted.items() if self.clock.now - at < 30 * 86400}
            return 200, self.page([{"userPrincipalName": upn} for upn in live if upn.startswith(prefix)], q)
        if method == "GET" and path == f"/directory/administrativeUnits/{self.admin_unit}/members/microsoft.graph.user":
            return 200, self.page([{"id": u.id, "employeeId": u.attributes.get("employeeId"), "userPrincipalName": u.upn} for u in self.users.values() if u.in_unit], q)
        if method == "POST" and path == f"/directory/administrativeUnits/{self.admin_unit}/members":
            return 201, {"id": self.create(body).id}
        m = re.fullmatch(r"/users/([^/]+)(/.*)?", path)
        if m:
            return self.user_route(method, m.group(1), m.group(2) or "", body, q)
        m = re.fullmatch(r"/groups/([^/]+)/members/(?:([^/]+)/)?\$ref", path)
        if m:
            group = self.groups[m.group(1)]
            uid = m.group(2) or body["@odata.id"].rsplit("/", 1)[1]
            u = self.visible(uid)
            if not u.in_unit:
                return 403, {"error": {"code": "Authorization_RequestDenied"}}
            if method == "POST":
                if uid in group["members"]:
                    return 400, {"error": {"message": "One or more added object references already exist for the following modified properties: 'members'."}}
                group["members"].add(uid)
                self.log("Add member to group", u, group=group["name"])
            else:
                if uid not in group["members"]:
                    raise KeyError(uid)
                group["members"].discard(uid)
                self.log("Remove member from group", u, group=group["name"])
            return 204, None
        raise KeyError(path)

    def user_route(self, method: str, uid: str, rest: str, body: Any, q: dict[str, str]) -> tuple[int, Any]:
        u = self.visible(uid)
        if method != "GET" and not u.in_unit:
            return 403, {"error": {"code": "Authorization_RequestDenied"}}
        if rest == "" and method == "PATCH":
            self.update(u, body)
            return 204, None
        if rest == "" and method == "DELETE":
            del self.users[uid]
            for g in self.groups.values():
                g["members"].discard(uid)
            self.deleted[u.upn] = self.clock.now
            self.log("Delete user", u)
            return 204, None
        if rest == "/memberOf/microsoft.graph.group":
            return 200, self.page([{"id": gid, "displayName": g["name"]} for gid, g in self.groups.items() if uid in g["members"]], q)
        if rest == "/manager/$ref":
            u.manager = body["@odata.id"].rsplit("/", 1)[1] if method == "PUT" else None
            self.log("Update user", u, changed={"Manager": u.manager or ""})
            return 204, None
        if rest == "/revokeSignInSessions":
            u.revoked_at = self.clock.now
            self.log("Invalidate all refresh tokens for a user", u)
            return 200, {"value": True}
        if rest == "/authentication/temporaryAccessPassMethods":
            if method == "POST":
                pid = str(uuid.uuid4())
                u.passes.append(pid)
                return 201, {"id": pid, "temporaryAccessPass": "".join(self.rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))}
            return 200, self.page([{"id": p} for p in u.passes], q)
        m = re.fullmatch(r"/authentication/temporaryAccessPassMethods/(.+)", rest)
        if m:
            if m.group(1) not in u.passes:
                raise KeyError(m.group(1))
            u.passes.remove(m.group(1))
            return 204, None
        raise KeyError(rest)

    def page(self, items: list[dict[str, Any]], q: dict[str, str]) -> dict[str, Any]:
        """100 to a page, as Graph pages."""
        skip = int(q.get("$skiptoken", 0))
        out: dict[str, Any] = {"value": items[skip : skip + 100]}
        if len(items) > skip + 100:
            rest = "&".join(f"{k}={v}" for k, v in q.items() if k != "$skiptoken")
            out["@odata.nextLink"] = f"https://graph.microsoft.com/v1.0{self.path}?$skiptoken={skip + 100}&{rest}"
        return out

    def user_json(self, u: User) -> dict[str, Any]:
        manager = self.users.get(u.manager or "")
        return {
            "id": u.id,
            "userPrincipalName": u.upn,
            "accountEnabled": u.enabled,
            **u.attributes,
            "manager": {"employeeId": manager.attributes.get("employeeId")} if manager else None,
        }

    # --- changes, and their logs ----------------------------------------------------------------------------------

    def create(self, body: dict[str, Any]) -> User:
        attrs = {k: v for k, v in body.items() if k in ("displayName", "givenName", "surname", "jobTitle", "department", "officeLocation", "employeeId", "employeeType")}
        u = User(str(uuid.uuid4()), body["userPrincipalName"], attrs, bool(body["accountEnabled"]), self.clock.now)
        self.users[u.id] = u
        self.log("Add user", u)
        return u

    def update(self, u: User, patch: dict[str, Any], by: str | None = None) -> None:
        if "accountEnabled" in patch:
            u.enabled = bool(patch["accountEnabled"])
        u.attributes.update({k: v for k, v in patch.items() if k != "accountEnabled"})
        self.log("Update user", u, changed={("AccountEnabled" if k == "accountEnabled" else k): json.dumps([v]) for k, v in patch.items()}, by=by)

    def log(self, operation: str, u: User, group: str | None = None, changed: dict[str, str] | None = None, by: str | None = None) -> None:
        targets: list[dict[str, Any]] = [
            {"id": u.id, "userPrincipalName": u.upn, "type": "User", "modifiedProperties": [{"displayName": k, "newValue": v} for k, v in (changed or {}).items()]}
        ]
        if group:
            targets.append({"displayName": group, "type": "Group"})
        initiated = {"user": {"userPrincipalName": by}} if by else {"app": {"appId": WORKFLOWS_APP, "displayName": "AccessFlow workflows"}}
        self.audit.append({"TimeGenerated": self.clock.now, "OperationName": operation, "InitiatedBy": initiated, "TargetResources": targets, "Result": "success"})

    # --- people and admins ----------------------------------------------------------------------------------------

    def find(self, employee_id: str) -> User | None:
        return next((u for u in self.users.values() if u.attributes.get("employeeId") == employee_id), None)

    def sign_in(self, employee_id: str, refresh_token: bool = False, app: str = "Microsoft 365", token_issued: float | None = None) -> str:
        """Someone signs in (or a saved session tries to): Entra's answer, logged like Entra logs it."""
        u = self.find(employee_id)
        if u is None:
            result, upn, uid = "50034", f"{employee_id.lower()}@unknown", ""
        else:
            upn, uid = u.upn, u.id
            if not u.enabled:
                result = "50057"  # the account is disabled
            elif refresh_token and token_issued is not None and token_issued < u.revoked_at:
                result = "50173"  # the session was revoked
            else:
                result = "0"
        table = "AADNonInteractiveUserSignInLogs" if refresh_token else "SigninLogs"
        self.signins.append(
            {"Table": table, "TimeGenerated": self.clock.now, "UserPrincipalName": upn, "UserId": uid, "ResultType": result, "AppDisplayName": app, "IPAddress": "198.51.100.25"}
        )
        return result

    def admin_enable(self, employee_id: str, admin: str) -> None:
        u = self.find(employee_id)
        if u:
            self.update(u, {"accountEnabled": True}, by=admin)

    def admin_add(self, employee_id: str, group: str, admin: str) -> None:
        u = self.find(employee_id)
        gid = next(k for k, g in self.groups.items() if g["name"] == group)
        if u:
            self.groups[gid]["members"].add(u.id)
            self.log("Add member to group", u, group=group, by=admin)

    def access(self, employee_id: str) -> tuple[bool, set[str]]:
        """What a worker can actually do right now: sign-in on, and which app groups."""
        u = self.find(employee_id)
        if u is None:
            return False, set()
        return u.enabled, {g["name"] for g in self.groups.values() if u.id in g["members"]}


class FakeVerifiedID:
    """Verified ID's request service and admin API: presentations, issuance, and revocation by indexed claim."""

    def __init__(self) -> None:
        self.requests: dict[str, dict[str, Any]] = {}
        self.credentials: dict[str, dict[str, Any]] = {}  # index claim -> {claims, revoked}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = urlparse(str(request.url)).path
        body = json.loads(request.content) if request.content else {}
        if path.endswith("/createPresentationRequest") or path.endswith("/createIssuanceRequest"):
            rid = str(uuid.uuid4())
            self.requests[rid] = {"kind": "presentation" if "Presentation" in path else "issuance", **body}
            return httpx.Response(
                201, json={"requestId": rid, "url": f"openid-vc://?request_uri=https://verifiedid.did.msidentity.com/v1.0/tenants/t/verifiableCredentials/{rid}", "expiry": 0}
            )
        m = re.search(r"/credentials$", path)
        if m and request.method == "GET":
            want = parse_qs(urlparse(str(request.url)).query).get("filter", [""])[0].removeprefix("indexclaimhash eq ")
            found = [{"id": k, "status": "revoked" if v["revoked"] else "valid"} for k, v in self.credentials.items() if v["hash"] == want]
            return httpx.Response(200, json={"value": found})
        m = re.search(r"/credentials/([^/]+)/revoke$", path)
        if m:
            self.credentials[m.group(1)]["revoked"] = True
            return httpx.Response(200, json={})
        return httpx.Response(404)

    def request(self, rid: str) -> dict[str, Any]:
        return self.requests[rid]

    def issued(self, index: str, claims: dict[str, str], hash_: str) -> None:
        self.credentials[index] = {"claims": claims, "revoked": False, "hash": hash_}
