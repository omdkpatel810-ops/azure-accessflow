"""The HR system's records: what HR knows at a given moment, built from the events HR has entered by then.

Each event has a time it takes effect and a time HR entered it. HR can only tell anyone about what it has
entered, so a leaving entered three days late is invisible for those three days, exactly as in real life.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any

DAY = 86400.0


@dataclass(frozen=True)
class Event:
    id: str
    worker: str
    kind: str  # hire, leave, withdraw, move, rename, leave-of-absence, return-from-leave
    effective: float
    entered: float
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class Period:
    start: float
    end: float | None = None
    withdrawn: bool = False
    start_entered: float = 0.0  # when HR entered the hire, and the leaving
    end_entered: float | None = None


@dataclass
class Record:
    """One worker, as HR knows them."""

    id: str
    personal_email: str = ""
    contractor: bool = False
    periods: list[Period] = field(default_factory=list)
    jobs: list[tuple[float, str, str, str | None]] = field(default_factory=list)  # (from, job, location, manager)
    names: list[tuple[float, str, str]] = field(default_factory=list)  # (from, preferred, surname)
    absences: list[list[float | None]] = field(default_factory=list)  # [start, end]
    events: list[Event] = field(default_factory=list)

    def at(self, t: float, items: list[Any]) -> Any:
        """The entry of a dated list in force at t (the first, if t is before them all)."""
        keys = [i[0] for i in items]
        k = bisect.bisect_right(keys, t) - 1
        return items[max(k, 0)]

    def job_at(self, t: float) -> tuple[str, str, str | None]:
        _, job, location, manager = self.at(t, self.jobs)
        return job, location, manager

    def name_at(self, t: float) -> tuple[str, str]:
        _, preferred, surname = self.at(t, self.names)
        return preferred, surname

    def period_at(self, t: float, lead: float = 0.0) -> Period | None:
        """The employment period that has begun (counting `lead` before its start) by t: the latest one."""
        live = [p for p in self.periods if not p.withdrawn and p.start - lead <= t]
        return live[-1] if live else None

    def absent_at(self, t: float) -> bool:
        return any(a[0] <= t and (a[1] is None or t < a[1]) for a in self.absences if a[0] is not None)

    def transitions(self, lead: float, keep: float) -> list[float]:
        """Every moment this worker's account should change: for the sweep and the timers."""
        out = []
        for p in self.periods:
            out += [p.start - lead, p.start]
            if p.end is not None:
                out += [p.end, p.end + keep]
        out += [j[0] for j in self.jobs[1:]] + [n[0] for n in self.names[1:]]
        out += [a for pair in self.absences for a in pair if a is not None]
        return sorted(out)


def apply(record: Record, e: Event) -> None:
    d = e.data
    record.events.append(e)
    if e.kind == "hire":
        record.personal_email = d.get("personal_email", record.personal_email)
        record.contractor = bool(d.get("contractor", False))
        record.periods.append(Period(e.effective, start_entered=e.entered))
        record.jobs.append((e.effective, d["job"], d["location"], d.get("manager")))
        record.names.append((e.effective, d["preferred"], d["surname"]))
    elif e.kind == "leave":
        record.periods[-1].end = e.effective
        record.periods[-1].end_entered = e.entered
    elif e.kind == "withdraw":
        record.periods[-1].withdrawn = True
    elif e.kind == "move":
        record.jobs.append((e.effective, d["job"], d["location"], d.get("manager")))
        record.contractor = bool(d.get("contractor", record.contractor))
    elif e.kind == "rename":
        record.names.append((e.effective, d["preferred"], d["surname"]))
    elif e.kind == "leave-of-absence":
        record.absences.append([e.effective, None])
    else:  # return-from-leave
        record.absences[-1][1] = e.effective
    record.jobs.sort(key=lambda j: j[0])
    record.names.sort(key=lambda n: n[0])


class HR:
    """The records, and what HR can say at time `now`: only what it has entered by then."""

    def __init__(self, events: list[Event], lead: float = 3 * DAY, keep: float = 30 * DAY) -> None:
        self.events = sorted(events, key=lambda e: (e.entered, e.effective, e.id))
        self.entered_at = [e.entered for e in self.events]
        self.lead, self.keep = lead, keep
        self._now = -1e18
        self._records: dict[str, Record] = {}
        self._applied = 0
        self._transitions: list[tuple[float, str]] = []

    def advance(self, now: float) -> None:
        """Bring the records up to `now` (time only moves forward, as HR's does)."""
        if now < self._now:
            raise ValueError("HR's clock only moves forward")
        self._now = now
        k = bisect.bisect_right(self.entered_at, now)
        touched = set()
        for e in self.events[self._applied : k]:
            apply(self._records.setdefault(e.worker, Record(e.worker)), e)
            touched.add(e.worker)
        self._applied = k
        if touched:
            self._transitions = [(t, w) for t, w in self._transitions if w not in touched]
            for w in touched:
                self._transitions += [(t, w) for t in self._records[w].transitions(self.lead, self.keep)]
            self._transitions.sort()

    def record(self, worker: str, now: float) -> Record | None:
        self.advance(now)
        return self._records.get(worker)

    def workers(self, now: float) -> list[str]:
        self.advance(now)
        return sorted(self._records)

    def entered(self, since: float, until: float) -> list[Event]:
        """What HR entered in (since, until]: the notices it sends, and what the sweep asks for."""
        self.advance(until)
        lo, hi = bisect.bisect_right(self.entered_at, since), bisect.bisect_right(self.entered_at, until)
        return self.events[lo:hi]

    def due(self, since: float, until: float) -> list[str]:
        """Workers whose account should change in (since, until], by what HR knows at `until`."""
        self.advance(until)
        lo = bisect.bisect_right(self._transitions, (since, "￿"))
        hi = bisect.bisect_right(self._transitions, (until, "￿"))
        return sorted({w for _, w in self._transitions[lo:hi]})


def view(record: Record, now: float) -> dict[str, Any]:
    """A record as the HR API serves it: the timeline HR knows, nothing more."""
    return {
        "id": record.id,
        "personal_email": record.personal_email,
        "contractor": record.contractor,
        "periods": [{"start": p.start, "end": p.end, "withdrawn": p.withdrawn, "start_entered": p.start_entered, "end_entered": p.end_entered} for p in record.periods],
        "jobs": [{"from": f, "job": j, "location": loc, "manager": m} for f, j, loc, m in record.jobs],
        "names": [{"from": f, "preferred": p, "surname": s} for f, p, s in record.names],
        "absences": [{"start": a[0], "end": a[1]} for a in record.absences],
        "as_of": now,
    }


def from_view(v: dict[str, Any]) -> Record:
    return Record(
        id=v["id"],
        personal_email=v["personal_email"],
        contractor=v["contractor"],
        periods=[Period(p["start"], p["end"], p["withdrawn"], p["start_entered"], p["end_entered"]) for p in v["periods"]],
        jobs=[(j["from"], j["job"], j["location"], j["manager"]) for j in v["jobs"]],
        names=[(n["from"], n["preferred"], n["surname"]) for n in v["names"]],
        absences=[[a["start"], a["end"]] for a in v["absences"]],
    )
