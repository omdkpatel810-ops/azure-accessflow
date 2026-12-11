"""What a worker's account should be at a given moment, from what HR knows. One function, used by every trigger.

| Stage | Account | Sign-in | Groups |
|---|---|---|---|
| more than 3 days before day one | none | | |
| 3 days before day one | exists | off | none |
| employed | exists | on | the job's |
| on leave of absence | exists | off | none |
| left | exists | off | none |
| 30 days after leaving | deleted | | |
| offer withdrawn | deleted | | |
"""

from __future__ import annotations

from dataclasses import dataclass, field

from accessflow.company import Company
from accessflow.hr.records import DAY, Record


@dataclass(frozen=True)
class Desired:
    exists: bool
    enabled: bool = False
    groups: frozenset[str] = frozenset()
    attributes: dict[str, str] = field(default_factory=dict)
    manager: str | None = None  # the manager's worker ID
    stage: str = "none"


def desired(company: Company, record: Record | None, now: float) -> Desired:
    if record is None:
        return Desired(False, stage="unknown to HR")
    rules = company.rules
    lead, keep = rules["account_before_start_days"] * DAY, rules["delete_after_days"] * DAY
    if record.periods and all(p.withdrawn for p in record.periods):
        return Desired(False, stage="offer withdrawn")
    period = record.period_at(now, lead)
    if period is None:
        return Desired(False, stage="not started")
    if period.end is not None and now >= period.end + keep:
        return Desired(False, stage="deleted")
    job_key, location, manager = record.job_at(max(now, period.start))
    job = company.jobs[job_key]
    preferred, surname = record.name_at(max(now, period.start))
    attributes = {
        "displayName": f"{preferred} {surname}",
        "givenName": preferred,
        "surname": surname,
        "jobTitle": job.title,
        "department": job.department,
        "officeLocation": company.locations[location],
        "employeeId": record.id,
        "employeeType": "Contractor" if record.contractor else "Employee",
    }
    if now < period.start:
        return Desired(True, False, frozenset(), attributes, manager, "before day one")
    if period.end is not None and now >= period.end:
        return Desired(True, False, frozenset(), attributes, manager, "left")
    if record.absent_at(now):
        return Desired(True, False, frozenset(), attributes, manager, "on leave")
    return Desired(True, True, frozenset(company.groups(job_key)), attributes, manager, "employed")


def next_change(company: Company, record: Record, now: float) -> float | None:
    """When this account next needs work, for the timer the workflows set (capped by the queue's 7 days)."""
    rules = company.rules
    upcoming = [t for t in record.transitions(rules["account_before_start_days"] * DAY, rules["delete_after_days"] * DAY) if t > now]
    return min(upcoming) if upcoming else None


def left_at(record: Record, now: float) -> float | None:
    """When the worker's latest employment ended, if it has by `now`."""
    ended = [p.end for p in record.periods if not p.withdrawn and p.end is not None and p.end <= now]
    return max(ended) if ended else None
