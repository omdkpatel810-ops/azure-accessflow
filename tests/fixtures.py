"""Rows shaped like the Log Analytics tables, for the rules' tests and the Kusto check."""

from __future__ import annotations

from typing import Any

from accessflow.fakes import WORKFLOWS_APP

NOW = 1_830_000_000.0  # 2027-12-27, a fixed "now"
ADMIN = "it-admin@northwind.example.com"


def signin(upn: str, result: str = "0", t: float = NOW - 60, table: str = "SigninLogs") -> dict[str, Any]:
    return {
        "Table": table,
        "TimeGenerated": t,
        "UserPrincipalName": upn,
        "UserId": "u-" + upn.split("@")[0],
        "ResultType": result,
        "AppDisplayName": "Microsoft 365",
        "IPAddress": "198.51.100.25",
    }


def audit(op: str, upn: str, t: float = NOW - 60, by: str | None = None, enabled: bool | None = None, group: str | None = None) -> dict[str, Any]:
    props = [{"displayName": "AccountEnabled", "newValue": "[true]" if enabled else "[false]"}] if enabled is not None else []
    targets: list[dict[str, Any]] = [{"id": "u-" + upn.split("@")[0], "userPrincipalName": upn, "type": "User", "modifiedProperties": props}]
    if group:
        targets.append({"displayName": group, "type": "Group"})
    initiated = {"user": {"userPrincipalName": by}} if by else {"app": {"appId": WORKFLOWS_APP, "displayName": "AccessFlow workflows"}}
    return {"TimeGenerated": t, "OperationName": op, "InitiatedBy": initiated, "TargetResources": targets, "Result": "success"}


def record(action: str, worker: str, t: float = NOW - 60, **extra: Any) -> dict[str, Any]:
    row = {
        "TimeGenerated": t,
        "WorkerId": worker,
        "AccountId": "",
        "Upn": "",
        "Action": action,
        "Target": "",
        "Reason": "timer",
        "LeftAt": None,
        "DueAt": None,
        "OutlivedSeconds": None,
    }
    row.update(extra)
    return row


def view(**tables: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {"SigninLogs": [], "AADNonInteractiveUserSignInLogs": [], "AuditLogs": [], "AccessFlow_CL": []}
    for k, rows in tables.items():
        out[k] = rows
    return out


def scenario(now: float = NOW) -> dict[str, list[dict[str, Any]]]:
    """Every rule's catches and near misses at once, dated relative to `now`."""
    shift = now - NOW
    a = "amir.okafor@northwind.example.com"  # left, tried twice (once by refresh token)
    b = "grace.tremblay@northwind.example.com"  # left on day 1, HR entered it on day 3, signed in on day 2
    c = "noah.roy@northwind.example.com"  # left, rehired a month later: his sign-ins after that are fine
    rows = view(
        SigninLogs=[signin(a, "50057"), signin(b, "0", NOW - 2 * 86400), signin(c, "0", NOW - 3600), signin("liam.kim@northwind.example.com", "0")],
        AADNonInteractiveUserSignInLogs=[signin(a, "50057", table="AADNonInteractiveUserSignInLogs")],
        AuditLogs=[
            audit("Update user", c, enabled=True),  # the workflows, rehiring: fine
            audit("Update user", b, by=ADMIN, enabled=True),
            audit("Update user", a, by=ADMIN, enabled=False),  # turned off by hand: not this rule's business
            audit("Add member to group", b, by=ADMIN, group="app-finance-analyst"),
            audit("Add member to group", c, by=ADMIN, group="distribution-all-staff"),  # not an app group
            audit("Add member to group", c, group="app-pos-cashier"),  # the workflows
        ],
        AccessFlow_CL=[
            record("leaver-done", "E1001", Upn=a, LeftAt=NOW - 5 * 86400, OutlivedSeconds=4.0),
            record("leaver-done", "E1002", NOW - 3600 * 20, Upn=b, LeftAt=NOW - 3 * 86400, OutlivedSeconds=7.0),
            record("leaver-done", "E1003", NOW - 40 * 86400, Upn=c, LeftAt=NOW - 40 * 86400, OutlivedSeconds=3.0),
            record("enable", "E1003", NOW - 9 * 86400, Upn=c),
            record("leaver-expected", "E1004", NOW - 86400, DueAt=NOW - 1800),  # due half an hour ago, not done
            record("leaver-expected", "E1005", NOW - 86400, DueAt=NOW - 600),  # due ten minutes ago: not late yet
            record("leaver-done", "E1006", NOW - 3600, Upn="x@northwind.example.com", LeftAt=NOW - 7200, OutlivedSeconds=1200.0),  # too slow
            record("sweep", "", NOW - 1500),
        ],
    )
    for table in rows.values():
        for r in table:
            for k in ("TimeGenerated", "LeftAt", "DueAt"):
                if r.get(k) is not None:
                    r[k] += shift
    return rows
