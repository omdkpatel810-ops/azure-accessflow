"""Python twins of the Sentinel rules: the same logic as each detections/*.kql, over rows shaped like the Log
Analytics tables. The tests pin each twin to rows with known answers, CI checks each twin against its query on
the Kusto emulator (tools/kusto_check.py), and `python -m accessflow alerts` runs them over the simulated year.
"""

from __future__ import annotations

import bisect
from collections import defaultdict
from collections.abc import Callable
from typing import Any

Rows = list[dict[str, Any]]
View = dict[str, Rows]  # table name -> rows
MINUTE = 60.0


def disabled_account_signin(v: View, now: float, app_id: str) -> Rows:
    out: dict[str, dict[str, Any]] = {}
    for r in v.get("SigninLogs", []) + v.get("AADNonInteractiveUserSignInLogs", []):
        if r["ResultType"] == "50057":
            o = out.setdefault(r["UserPrincipalName"], {"UserPrincipalName": r["UserPrincipalName"], "Attempts": 0, "FirstSeen": r["TimeGenerated"]})
            o["Attempts"] += 1
            o["FirstSeen"] = min(o["FirstSeen"], r["TimeGenerated"])
    return list(out.values())


def leaver_signed_in(v: View, now: float, app_id: str) -> Rows:
    leavers: dict[tuple[str, str], float] = {}
    enabled: dict[str, float] = {}
    for r in v.get("AccessFlow_CL", []):
        if r["Action"] == "leaver-done":
            key = (r["Upn"], r["WorkerId"])
            leavers[key] = max(leavers.get(key, r["LeftAt"]), r["LeftAt"])
        elif r["Action"] == "enable":
            enabled[r["Upn"]] = max(enabled.get(r["Upn"], r["TimeGenerated"]), r["TimeGenerated"])
    out: dict[tuple[str, str, float], dict[str, Any]] = {}
    for s in v.get("SigninLogs", []):
        if s["ResultType"] != "0":
            continue
        for (upn, worker), left in leavers.items():
            if upn != s["UserPrincipalName"]:
                continue
            last = enabled.get(upn)
            if s["TimeGenerated"] > left and (last is None or last < left or s["TimeGenerated"] < last):
                o = out.setdefault((upn, worker, left), {"UserPrincipalName": upn, "WorkerId": worker, "LeftAt": left, "SignIns": 0, "FirstSeen": s["TimeGenerated"]})
                o["SignIns"] += 1
                o["FirstSeen"] = min(o["FirstSeen"], s["TimeGenerated"])
    return list(out.values())


def _by_hand(r: dict[str, Any], app_id: str) -> bool:
    return (r["InitiatedBy"].get("app") or {}).get("appId") != app_id


def enabled_by_hand(v: View, now: float, app_id: str) -> Rows:
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in v.get("AuditLogs", []):
        if r["OperationName"] != "Update user" or not _by_hand(r, app_id):
            continue
        actor = (r["InitiatedBy"].get("user") or {}).get("userPrincipalName", "")
        for t in r["TargetResources"]:
            for p in t.get("modifiedProperties", []):
                if p["displayName"] == "AccountEnabled" and "true" in str(p["newValue"]):
                    key = (t.get("userPrincipalName", ""), actor)
                    o = out.setdefault(key, {"Upn": key[0], "Actor": actor, "FirstSeen": r["TimeGenerated"]})
                    o["FirstSeen"] = min(o["FirstSeen"], r["TimeGenerated"])
    return list(out.values())


def app_access_by_hand(v: View, now: float, app_id: str) -> Rows:
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in v.get("AuditLogs", []):
        if r["OperationName"] != "Add member to group" or not _by_hand(r, app_id):
            continue
        targets = r["TargetResources"]
        upn = targets[0].get("userPrincipalName", "")
        group = targets[1].get("displayName", "") if len(targets) > 1 else ""
        actor = (r["InitiatedBy"].get("user") or {}).get("userPrincipalName", "")
        if group.startswith("app-"):
            o = out.setdefault((upn, group, actor), {"Upn": upn, "Group": group, "Actor": actor, "FirstSeen": r["TimeGenerated"]})
            o["FirstSeen"] = min(o["FirstSeen"], r["TimeGenerated"])
    return list(out.values())


def leaver_overdue(v: View, now: float, app_id: str) -> Rows:
    expected: dict[str, float] = {}
    done: dict[str, tuple[float, float]] = {}
    for r in v.get("AccessFlow_CL", []):
        w = r["WorkerId"]
        if r["Action"] == "leaver-expected":
            expected[w] = max(expected.get(w, r["DueAt"]), r["DueAt"])
        elif r["Action"] == "leaver-done":
            t, o = done.get(w, (r["TimeGenerated"], r["OutlivedSeconds"]))
            done[w] = (max(t, r["TimeGenerated"]), max(o, r["OutlivedSeconds"]))
    out = []
    for w in sorted(set(expected) | set(done)):
        due = expected.get(w)
        finished, outlived = done.get(w, (None, None))
        late = due is not None and (finished is None or finished < due) and due < now - 15 * MINUTE
        if late or (outlived is not None and outlived > 900):
            out.append({"WorkerId": w, "DueAt": due, "Done": finished, "Outlived": outlived})
    return out


def workflows_stopped(v: View, now: float, app_id: str) -> Rows:
    sweeps = [r["TimeGenerated"] for r in v.get("AccessFlow_CL", []) if r["Action"] == "sweep"]
    last = max(sweeps) if sweeps else None
    return [{"LastSweep": last}] if last is None or last < now - 20 * MINUTE else []


RULES: dict[str, Callable[[View, float, str], Rows]] = {
    "disabled-account-signin": disabled_account_signin,
    "leaver-signed-in": leaver_signed_in,
    "enabled-by-hand": enabled_by_hand,
    "app-access-by-hand": app_access_by_hand,
    "leaver-overdue": leaver_overdue,
    "workflows-stopped": workflows_stopped,
}


# --- running the rules over a year --------------------------------------------------------------------------------


def _seconds(duration: str) -> float:
    n = int(duration.strip("PTMHD"))
    return n * {"M": 60, "H": 3600, "D": 86400}[duration[-1]]


class Window:
    """The rows of each table between two times, quickly: the tables are sorted once."""

    def __init__(self, view: View) -> None:
        self.tables = {k: sorted(rows, key=lambda r: r["TimeGenerated"]) for k, rows in view.items()}
        self.times = {k: [r["TimeGenerated"] for r in rows] for k, rows in self.tables.items()}

    def between(self, start: float, end: float) -> View:
        return {k: rows[bisect.bisect_left(self.times[k], start) : bisect.bisect_right(self.times[k], end)] for k, rows in self.tables.items()}


def alerts(rules: list[Any], view: View, start: float, end: float, app_id: str) -> list[dict[str, Any]]:
    """Every alert the rules raise over [start, end): near-real-time rules each minute over the minute's new rows,
    scheduled rules on their frequency over their period. The same rule and entities alert once."""
    window = Window(view)
    seen: set[tuple[str, str]] = set()
    out = []
    for rule in rules:
        step = MINUTE if rule.kind == "nrt" else _seconds(rule.frequency)
        lookback = MINUTE if rule.kind == "nrt" else _seconds(rule.period)
        quiet = defaultdict(int)
        t = start + step
        while t <= end:
            for row in RULES[rule.id](window.between(t - lookback, t), t, app_id):
                key = (rule.id, "|".join(f"{k}={row[k]}" for k in sorted(row) if k not in ("Attempts", "SignIns", "FirstSeen", "Done", "Outlived", "LastSweep")))
                if key not in seen:
                    seen.add(key)
                    out.append({"rule": rule.id, "name": rule.name, "severity": rule.severity, "at": t, **row})
                quiet[rule.id] += 1
            t += step
    return out
