"""Milestones 1 to 4 in virtual time: the HR system's year, run through the real workflow code against the
stand-ins for Graph and Verified ID, with every trigger (HR's notices, the timers, the sweep, the nightly pass)
and everything people do (sign in, onboard, try their old account, change access by hand).

How long access took is measured from the stand-in's own state, not from what the workflows report: after
every reconcile, each obligation (a hire's access on, a mover's groups changed, a leaver's access gone) is
checked against what the worker can actually do.
"""

from __future__ import annotations

import heapq
import json
import random
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from accessflow.company import ROOT, Company
from accessflow.engine.graph import Graph, GraphError
from accessflow.engine.onboarding import Onboarding
from accessflow.engine.stores import MemoryAudit, MemoryMailbox, MemoryState
from accessflow.engine.verifiedid import VerifiedID, index_hash
from accessflow.engine.workflows import HRSource, Workflows
from accessflow.fakes import Clock, FakeGraph, FakeVerifiedID
from accessflow.hr.people import Year, year_days
from accessflow.hr.records import DAY, HR, Event, Record

CONTRACT = "northwind-employee"


class SimHR(HRSource):
    def __init__(self, hr: HR, clock: Clock) -> None:
        self.hr, self.clock = hr, clock

    def record(self, worker: str) -> Record | None:
        return self.hr.record(worker, self.clock.now)

    def entered(self, since: float, until: float) -> list[str]:
        return [e.worker for e in self.hr.entered(since, until)]

    def due(self, since: float, until: float) -> list[str]:
        return self.hr.due(since, until)

    def workers(self) -> list[str]:
        return self.hr.workers(self.clock.now)


@dataclass
class Obligation:
    kind: str  # hire, move, leave
    worker: str
    since: float  # its last moment of work, or HR's entry if that was later
    event: Event
    done: float | None = None
    trigger: str = ""


@dataclass
class Result:
    year: Year
    obligations: list[Obligation]
    graph: FakeGraph
    audit: MemoryAudit
    mailbox: MemoryMailbox
    vid: FakeVerifiedID
    stats: dict[str, Any] = field(default_factory=dict)


class Simulation:
    def __init__(self, company: Company, year: Year, seed: int = 2027, lose_notices: float = 0.01) -> None:
        self.c, self.y, self.rng, self.lose = company, year, random.Random(seed), lose_notices
        self.clock = Clock(year.start)
        self.hr = HR(year.events, company.rules["account_before_start_days"] * DAY, company.rules["delete_after_days"] * DAY)
        self.graph = FakeGraph(self.clock, company.all_groups())
        self.vid = FakeVerifiedID()
        self.state, self.audit, self.mail = MemoryState(), MemoryAudit(), MemoryMailbox()
        self.heap: list[tuple[float, int, str, Any]] = []
        self.seq = 0
        client = Graph(httpx.Client(transport=self.graph.transport()), self.graph.admin_unit, company.upn_domain, sleep=self.clock.sleep)
        self.client = client
        vid_client = VerifiedID(
            httpx.Client(transport=self.vid.transport()),
            "did:web:northwind.example.com",
            CONTRACT,
            ["did:web:idcheck.example.com"],
            "https://workflows.example.com/api/verifiedid",
            "callback-key",
        )
        self.onboarding = Onboarding(
            b"lab-only signing key", "https://workflows.example.com", vid_client, client, self.state, self.audit, self.mail, SimHR(self.hr, self.clock).record, self.clock
        )
        self.wf = Workflows(company, SimHR(self.hr, self.clock), client, self, self.state, self.audit, self.mail, self.clock, self.onboarding.link, vid_client.revoke)
        self.obligations: list[Obligation] = []
        self.stats: dict[str, Any] = {"lost_notices": 0, "failures": 0, "verified": 0, "mismatch": 0, "credentials": 0, "attempts_refused": 0, "attempts": 0}

    # --- the workflows' timers land on the simulation's own queue -------------------------------------------------

    def set(self, worker: str, due: float, now: float, reason: str) -> None:
        self.push(min(due, now + self.c.rules["timer_max_days"] * DAY), "timer", worker)

    def push(self, at: float, kind: str, payload: Any) -> None:
        self.seq += 1
        heapq.heappush(self.heap, (at, self.seq, kind, payload))

    # --- the year -------------------------------------------------------------------------------------------------

    def plan_year(self) -> None:
        y = self.y
        for e in y.events:
            if e.entered >= y.start or e.effective >= y.start:
                self.push(max(e.entered, y.start), "entry", e)
            if e.kind in ("hire", "move", "leave") and y.start <= max(e.effective, e.entered) < y.end:
                self.obligations.append(Obligation(e.kind, e.worker, max(e.effective, e.entered), e))
        t = y.start + 30  # the sweep's schedule: 30 seconds past every fifth minute
        while t < y.end:
            self.push(t, "sweep", None)
            t += self.c.rules["sweep_minutes"] * 60
        for d in year_days(y):
            self.push(d.replace(hour=2).timestamp(), "nightly", None)
            if d.weekday() < 5:
                self.push(d.replace(hour=9, minute=15).timestamp(), "sign-ins", None)
        for e in y.events:
            if e.kind == "hire" and e.effective >= y.start:
                self.push(max(e.effective, e.entered) + 600, "onboard", e)
        for a in y.attempts:
            self.push(a["at"], "attempt", a)
        for i in y.incidents:
            self.push(i["at"], "incident", i)
        # Everyone already here on 1 January has an account: the first nightly pass makes them, before the year.
        self.clock.now = y.start - 3600
        self.wf.nightly()
        self.clock.now = y.start

    def run(self) -> Result:
        self.plan_year()
        withdrawn = {e.worker for e in self.y.events if e.kind == "withdraw"}
        self.obligations = [o for o in self.obligations if not (o.kind == "hire" and o.worker in withdrawn)]
        while self.heap:  # pragma: no branch - the year's last events are always past its end
            at, _, kind, payload = heapq.heappop(self.heap)
            if at >= self.y.end:
                break
            self.clock.now = max(self.clock.now, at)
            getattr(self, "on_" + kind.replace("-", "_"))(payload)
        self.stats.update(requests=self.graph.requests, retries=self.client.retries)
        return Result(self.y, self.obligations, self.graph, self.audit, self.mail, self.vid, self.stats)

    def reconcile(self, worker: str, reason: str) -> None:
        try:
            self.wf.reconcile(worker, reason)
        except GraphError:
            self.stats["failures"] += 1
        self.check(worker, reason)

    def check(self, worker: str, reason: str) -> None:
        enabled, groups = self.graph.access(worker)
        record = self.hr.record(worker, self.clock.now)
        for o in self.obligations:
            if o.worker != worker or o.done is not None or o.since > self.clock.now:
                continue
            if o.kind == "leave":
                ok = not enabled and not groups
            elif o.kind == "hire":
                ok = enabled and groups == self.c.groups(o.event.data["job"])
            else:  # a move: the new job's groups, unless the worker has since left or gone on leave
                ok = groups == self.c.groups(o.event.data["job"]) or (record is not None and not record.period_at(self.clock.now)) or not enabled
            if ok:
                o.done, o.trigger = self.clock.now, reason

    def on_entry(self, e: Event) -> None:
        self.hr.advance(self.clock.now)
        if self.rng.random() < self.lose:
            self.stats["lost_notices"] += 1
            return
        self.push(self.clock.now + self.rng.uniform(5, 50), "notice", e)

    def on_notice(self, e: Event) -> None:
        self.reconcile(e.worker, f"hr:{e.id}")

    def on_timer(self, worker: str) -> None:
        self.reconcile(worker, "timer")

    def on_sweep(self, _: None) -> None:
        before = {o.worker for o in self.obligations if o.done is None}
        try:
            workers = self.wf.sweep()
        except GraphError:
            self.stats["failures"] += 1
            return
        for w in set(workers) & before:
            self.check(w, "sweep")

    def on_nightly(self, _: None) -> None:
        for w in self.hr.workers(self.clock.now):
            self.reconcile(w, "nightly")

    def on_sign_ins(self, _: None) -> None:
        for w in self.hr.workers(self.clock.now):
            enabled, _groups = self.graph.access(w)
            if enabled:
                self.graph.sign_in(w, app="Point of Sale" if w.endswith(("1", "3", "5", "7")) else "Microsoft 365")

    def on_attempt(self, a: dict[str, Any]) -> None:
        self.stats["attempts"] += 1
        result = self.graph.sign_in(a["worker"], refresh_token=a["refresh_token"], token_issued=a["at"] - 2 * DAY)
        if result != "0" and not a.get("backdated"):
            self.stats["attempts_refused"] += 1

    def on_incident(self, i: dict[str, Any]) -> None:
        if i["enable"]:
            self.graph.admin_enable(i["worker"], i["admin"])
        self.graph.admin_add(i["worker"], i["add_group"], i["admin"])

    def on_onboard(self, e: Event) -> None:
        """Day one: the hire opens their link, their wallet presents an identity check, the page gets the pass."""
        mail = [m for m in self.mail.sent if m["to"] == e.data["personal_email"]]
        if not mail:
            return
        token = mail[-1]["body"].split("token=")[1].split(" ")[0]
        request = self.onboarding.start(token)
        if request is None:
            return
        given, surname = self.y.who(e.worker, self.clock.now)
        state = self.vid.request(request["requestId"])["callback"]["state"]
        self.onboarding.callback(
            {"state": state, "requestStatus": "presentation_verified", "verifiedCredentialsData": [{"claims": {"firstName": given, "lastName": surname}}]},
            "callback-key",
            "callback-key",
        )
        shown = self.onboarding.poll(token)
        if shown and shown["status"] == "pass":
            self.stats["verified"] += 1
            offer = self.onboarding.offer_credential(token)
            if offer:  # pragma: no branch - a verified hire always has a record
                self.vid.issued(f"cred-{e.worker}-{len(self.vid.credentials)}", {"employeeId": e.worker}, index_hash(CONTRACT, e.worker))
                self.onboarding.callback(
                    {"state": self.vid.request(offer["requestId"])["callback"]["state"], "requestStatus": "issuance_successful"}, "callback-key", "callback-key"
                )
                self.stats["credentials"] += 1
        elif shown and shown["status"] == "mismatch":  # pragma: no branch - otherwise still waiting: nothing to count
            self.stats["mismatch"] += 1


# --- the report ---------------------------------------------------------------------------------------------------


def summary(r: Result) -> dict[str, Any]:
    def stats(kind: str) -> dict[str, Any]:
        done = [o for o in r.obligations if o.kind == kind and o.done is not None]
        times = [o.done - o.since for o in done]  # type: ignore[operator]
        return {
            "count": len([o for o in r.obligations if o.kind == kind]),
            "done": len(done),
            "median_s": round(statistics.median(times), 1) if times else None,
            "slowest_s": round(max(times), 1) if times else None,
            "within_15_min": sum(t <= 900 for t in times),
            "triggers": dict(sorted({t: sum(1 for o in done if o.trigger.split(":")[0] == t) for t in {o.trigger.split(":")[0] for o in done}}.items())),
        }

    leaves = [o for o in r.obligations if o.kind == "leave"]
    late = [o for o in leaves if o.event.entered > o.event.effective + 3600]
    return {
        "hires": stats("hire"),
        "moves": stats("move"),
        "leavers": stats("leave"),
        "backdated_leavers_done_after_entry_s": sorted(round(o.done - o.event.entered, 1) for o in late if o.done),  # type: ignore[operator]
        "graph": {"requests": r.stats["requests"], "retries": r.stats["retries"], "failures": r.stats["failures"]},
        "lost_notices": r.stats["lost_notices"],
        "onboarding": {
            "verified": r.stats["verified"],
            "name_mismatch": r.stats["mismatch"],
            "credentials": r.stats["credentials"],
            "credentials_revoked": sum(c["revoked"] for c in r.vid.credentials.values()),
        },
        "leaver_attempts": {"tried": r.stats["attempts"] - len(late), "refused": r.stats["attempts_refused"]},
        "log_rows": {
            "SigninLogs": sum(1 for s in r.graph.signins if s["Table"] == "SigninLogs"),
            "AADNonInteractiveUserSignInLogs": sum(1 for s in r.graph.signins if s["Table"] != "SigninLogs"),
            "AuditLogs": len(r.graph.audit),
            "AccessFlow_CL": len(r.audit.records),
        },
    }


def save(r: Result, s: dict[str, Any], out: Path = ROOT / "results" / "year") -> None:
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(s, indent=2) + "\n")
    rows = [
        {
            "worker": o.worker,
            "kind": o.kind,
            "since": o.since,
            "done": o.done,
            "seconds": None if o.done is None else round(o.done - o.since, 1),
            "trigger": o.trigger,
            "reason": o.event.data.get("reason", o.event.data.get("change", "")),
        }
        for o in r.obligations
    ]
    (out / "obligations.json").write_text(json.dumps(rows, indent=1) + "\n")
