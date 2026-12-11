"""The workflows: every trigger runs `reconcile` for a worker. Joiners, movers and leavers differ only in plan.

Triggers:

| Trigger | When |
|---|---|
| HR's notice | an event as HR enters it: within a minute |
| A timer | set by each reconcile for the worker's next change (a hidden queue message, up to 7 days ahead) |
| The sweep | every 5 minutes: anything HR entered, and anything that came due, since the last sweep |
| The nightly pass | everyone HR knows, and every account in the administrative unit HR doesn't |
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from accessflow.company import Company, mail_nickname
from accessflow.engine.graph import Graph
from accessflow.engine.plan import Step, plan
from accessflow.engine.stores import Audit, Mailbox, State, Timers
from accessflow.hr.records import DAY, Record
from accessflow.model import desired, left_at, next_change


class HRSource:
    """What the workflows ask the HR system (its API in Azure, the records directly in the simulation)."""

    def record(self, worker: str) -> Record | None: ...  # pragma: no cover - an interface
    def entered(self, since: float, until: float) -> list[str]: ...  # pragma: no cover
    def due(self, since: float, until: float) -> list[str]: ...  # pragma: no cover
    def workers(self) -> list[str]: ...  # pragma: no cover


class Workflows:
    def __init__(
        self,
        company: Company,
        hr: HRSource,
        graph: Graph,
        timers: Timers,
        state: State,
        audit: Audit,
        mailbox: Mailbox,
        clock: Callable[[], float],
        link: Callable[[str, float], str],
        revoke: Callable[[str], int],
    ) -> None:
        self.c, self.hr, self.graph, self.timers, self.state, self.audit, self.mail = company, hr, graph, timers, state, audit, mailbox
        self.clock, self.link, self.revoke = clock, link, revoke

    def log(self, worker: str, action: str, reason: str, **extra: Any) -> None:
        self.audit.write({"TimeGenerated": self.clock(), "WorkerId": worker, "Action": action, "Reason": reason, **extra})

    # --- reconcile ----------------------------------------------------------------------------------------------

    def reconcile(self, worker: str, reason: str) -> list[Step]:
        record = self.hr.record(worker)
        now = self.clock()
        want = desired(self.c, record, now)
        account = self.graph.account(worker)
        st = self.state.get(f"worker:{worker}")
        if account is not None:
            account.credential = worker if st.get("credential") else None
        steps = plan(account, want)
        user = account.id if account else ""
        upn = account.upn if account else ""
        fresh = False
        for step in steps:
            if step.action == "create":
                preferred, surname = want.attributes["givenName"], want.attributes["surname"]
                upn = self.graph.free_upn(mail_nickname(preferred, surname))
                user = self.graph.create(want.attributes, upn)
                fresh = True
                self.welcome(record, upn)  # type: ignore[arg-type]  # an account is only made for someone HR knows
            elif step.action == "disable":
                self.graph.update(user, {"accountEnabled": False})
            elif step.action == "revoke-sessions":
                self.graph.revoke_sessions(user)
            elif step.action == "delete-passes":
                self.graph.delete_passes(user)
            elif step.action == "remove-group":
                self.graph.remove_member(step.target, user)
            elif step.action == "revoke-credential":
                self.revoke(worker)
                st.pop("credential", None)
            elif step.action == "update":
                self.graph.update(user, step.data["attributes"], fresh=fresh)
            elif step.action == "set-manager":
                manager = self.graph.account(step.data["manager"]) if step.data["manager"] else None
                self.graph.set_manager(user, manager.id if manager else None, fresh=fresh)
            elif step.action == "add-group":
                self.graph.add_member(step.target, user, fresh=fresh)
            elif step.action == "enable":
                self.graph.update(user, {"accountEnabled": True}, fresh=fresh)
            else:  # delete
                self.graph.delete(user)
            self.log(worker, step.action, reason, AccountId=user, Upn=upn, Target=step.target)
        if record is not None:
            self.after(record, want.stage, steps, reason, st, upn)
        self.state.put(f"worker:{worker}", st)
        return steps

    def welcome(self, record: Record, upn: str) -> None:
        """Each new hire's onboarding link goes to their personal address when the account is made."""
        start = record.periods[-1].start
        url = self.link(record.id, start + 7 * DAY)
        self.mail.send(record.personal_email, "Your first day at Northwind Outfitters", f"Your account is {upn}. On your first day, open {url} to set up your sign-in.")

    def after(self, record: Record, stage: str, steps: list[Step], reason: str, st: dict[str, Any], upn: str = "") -> None:
        now = self.clock()
        period = record.periods[-1] if record.periods else None
        if period and period.end is not None and period.end > now and st.get("expected") != period.end:
            self.log(record.id, "leaver-expected", reason, DueAt=period.end)  # for the 15-minute rule
            st["expected"] = period.end
        left = left_at(record, now)
        if stage in ("left", "deleted") and left is not None and any(s.removes_access for s in steps):
            if st.get("left") != left:  # the leaving itself: how long the access outlived the worker
                entered = max((p.end_entered or 0) for p in record.periods if p.end == left)
                self.log(record.id, "leaver-done", reason, Upn=upn, LeftAt=left, OutlivedSeconds=round(now - max(left, entered), 1))
                st["left"] = left
            else:  # access someone gave back by hand, taken away again
                self.log(record.id, "access-removed-again", reason, Upn=upn, LeftAt=left)
        nxt = next_change(self.c, record, now)
        if nxt is not None and st.get("timer") != min(nxt, now + self.c.rules["timer_max_days"] * DAY):
            due = min(nxt, now + self.c.rules["timer_max_days"] * DAY)
            self.timers.set(record.id, due, now, "next change" if due == nxt else "re-arm")
            st["timer"] = due

    # --- the sweep and the nightly pass ---------------------------------------------------------------------------

    def sweep(self) -> list[str]:
        now = self.clock()
        since = self.state.get("sweep").get("at", now - self.c.rules["sweep_minutes"] * 60)
        workers = sorted(set(self.hr.entered(since, now)) | set(self.hr.due(since, now)))
        for w in workers:
            self.reconcile(w, "sweep")
        self.state.put("sweep", {"at": now})
        self.log("", "sweep", "sweep", Target=str(len(workers)))
        return workers

    def nightly(self) -> int:
        """Everyone, which catches whatever the other triggers missed and undoes changes made by hand."""
        known = set(self.hr.workers())
        orphans = {u["employeeId"] for u in self.graph.admin_unit_members() if u.get("employeeId") and u["employeeId"] not in known}
        for w in sorted(known | orphans):
            self.reconcile(w, "nightly")
        return len(known | orphans)
