"""company.yaml, checked and understood: jobs, apps and roles, and the access each job gets.

Every problem is reported at once. Apps are reached through groups, one per app role (app-pos-manager has
Point of Sale's manager role), so the workflows only ever change group memberships.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).parent.parent
RULE_KEYS = ("account_before_start_days", "delete_after_days", "leaver_minutes", "sweep_minutes", "timer_max_days")


class CompanyError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("company.yaml has problems:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = problems


@dataclass(frozen=True)
class Job:
    key: str
    title: str
    department: str
    at: str  # store or hq
    contractor: bool
    access: tuple[tuple[str, str], ...]  # (app, role)


@dataclass
class Company:
    raw: dict[str, Any]
    jobs: dict[str, Job]

    @property
    def name(self) -> str:
        return self.raw["company"]

    @property
    def upn_domain(self) -> str:
        return self.raw["upn_domain"]

    @property
    def locations(self) -> dict[str, str]:
        return self.raw["locations"]

    @property
    def stores(self) -> list[str]:
        return [k for k in self.locations if k != "hq"]

    @property
    def apps(self) -> dict[str, dict[str, Any]]:
        return self.raw["apps"]

    @property
    def rules(self) -> dict[str, int]:
        return self.raw["rules"]

    @property
    def headcount(self) -> dict[str, int]:
        return self.raw["headcount"]

    def access(self, job: str) -> dict[str, str]:
        """The job's role in each app: the highest, where it lists more than one."""
        out: dict[str, str] = {}
        for app, role in self.jobs[job].access:
            roles = self.apps[app]["roles"]
            if app not in out or roles.index(role) > roles.index(out[app]):
                out[app] = role
        return out

    def groups(self, job: str) -> set[str]:
        return {group_name(app, role) for app, role in self.access(job).items()}

    def all_groups(self) -> list[str]:
        return [group_name(app, role) for app, a in self.apps.items() for role in a["roles"]]

    def to_json(self) -> dict[str, Any]:
        """What Terraform needs: the apps and their roles, and the group for each."""
        return {
            "company": self.name,
            "upn_domain": self.upn_domain,
            "apps": {k: {"name": a["name"], "roles": {r: group_name(k, r) for r in a["roles"]}} for k, a in self.apps.items()},
            "groups": self.all_groups(),
            "rules": self.rules,
        }


def group_name(app: str, role: str) -> str:
    return f"app-{app}-{role}"


def mail_nickname(preferred: str, surname: str) -> str:
    """helene.dsouza from Hélène D'Souza: accents removed, only letters, digits and one dot."""

    def clean(text: str) -> str:
        plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
        return re.sub(r"[^a-z0-9]", "", plain.lower())

    return f"{clean(preferred)}.{clean(surname)}"


def load(path: Path = ROOT / "company.yaml") -> Company:
    return parse(yaml.safe_load(path.read_text()))


def parse(raw: dict[str, Any]) -> Company:
    problems: list[str] = []
    for key in ("company", "upn_domain", "locations", "apps", "jobs", "headcount", "rules"):
        if key not in raw:
            problems.append(f"no {key}")
    if problems:
        raise CompanyError(problems)
    if "hq" not in raw["locations"]:
        problems.append("locations: there must be an hq (the head office)")
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", str(raw["upn_domain"])):
        problems.append(f"upn_domain: {raw['upn_domain']!r} isn't a domain name")
    for app, a in raw["apps"].items():
        roles = a.get("roles") or []
        if not roles:
            problems.append(f"apps.{app}: no roles")
        elif len(set(roles)) != len(roles):
            problems.append(f"apps.{app}: a role is listed twice")
    jobs: dict[str, Job] = {}
    for key, j in raw["jobs"].items():
        if j.get("at") not in ("store", "hq"):
            problems.append(f"jobs.{key}.at: store or hq, not {j.get('at')!r}")
        access = []
        for item in j.get("access") or []:
            app, _, role = str(item).partition("/")
            if app not in raw["apps"]:
                problems.append(f"jobs.{key}.access: {item!r} names an app that isn't in apps")
            elif role not in raw["apps"][app].get("roles", []):
                problems.append(f"jobs.{key}.access: {item!r} names a role {app} doesn't have")
            else:
                access.append((app, role))
        if not access:
            problems.append(f"jobs.{key}.access: a job with no access")
        for field in ("title", "department"):
            if not j.get(field):
                problems.append(f"jobs.{key}.{field}: missing")
        jobs[key] = Job(key, str(j.get("title")), str(j.get("department")), str(j.get("at")), bool(j.get("contractor", False)), tuple(access))
    for job, n in raw["headcount"].items():
        if job not in raw["jobs"]:
            problems.append(f"headcount.{job}: no such job")
        elif not isinstance(n, int) or n < 0:
            problems.append(f"headcount.{job}: {n!r} isn't a number of people")
    if "store-manager" in raw["jobs"] and raw["headcount"].get("store-manager", 0) < len([k for k in raw["locations"] if k != "hq"]):
        problems.append("headcount.store-manager: every store needs a manager")
    for key in RULE_KEYS:
        v = raw["rules"].get(key)
        if not isinstance(v, int) or v <= 0:
            problems.append(f"rules.{key}: {v!r} must be a whole number above 0")
    if raw["rules"].get("timer_max_days", 0) > 7:
        problems.append("rules.timer_max_days: a queue message can be hidden for at most 7 days")
    if problems:
        raise CompanyError(problems)
    return Company(raw, jobs)
