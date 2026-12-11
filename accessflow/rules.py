"""The Sentinel rules in detections/: a YAML file and a KQL file each. Checked here, rendered into
infra/rules.json for Terraform (which fills in the workflows' identity), and run as Python twins over the
simulated year (accessflow/detect.py). CI runs each query and its twin on the Kusto emulator.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from accessflow.company import ROOT

KINDS = ("nrt", "scheduled")
SEVERITIES = ("Informational", "Low", "Medium", "High")
TACTICS = ("InitialAccess", "Persistence", "PrivilegeEscalation", "DefenseEvasion", "CredentialAccess", "Impact")
DURATION = re.compile(r"^P(T\d+[MH]|\d+D)$")


class RuleError(ValueError):
    def __init__(self, problems: list[str]) -> None:
        super().__init__("detections/ has problems:\n" + "\n".join(f"- {p}" for p in problems))
        self.problems = problems


@dataclass(frozen=True)
class Rule:
    id: str
    name: str
    description: str
    kind: str
    severity: str
    tactics: tuple[str, ...]
    techniques: tuple[str, ...]
    entities: tuple[dict[str, str], ...]
    group_by: tuple[str, ...]
    query: str
    frequency: str | None = None
    period: str | None = None

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "kind": self.kind,
            "severity": self.severity,
            "tactics": list(self.tactics),
            "techniques": list(self.techniques),
            "entities": list(self.entities),
            "group_by": list(self.group_by),
            "query": self.query,
            "frequency": self.frequency,
            "period": self.period,
        }


def load(folder: Path = ROOT / "detections") -> list[Rule]:
    problems: list[str] = []
    rules = []
    yamls = sorted(folder.glob("*.yaml"))
    for path in yamls:
        raw = yaml.safe_load(path.read_text()) or {}
        where = path.name
        kql = path.with_suffix(".kql")
        if raw.get("id") != path.stem:
            problems.append(f"{where}: id must be {path.stem!r}, its file name")
        if not kql.exists():
            problems.append(f"{where}: no {kql.name} beside it")
        kind = raw.get("kind")
        if kind not in KINDS:
            problems.append(f"{where}: kind must be nrt or scheduled")
        if kind == "scheduled":
            for f in ("frequency", "period"):
                if not DURATION.match(str(raw.get(f, ""))):
                    problems.append(f"{where}: a scheduled rule needs a {f} like PT5M, PT1H or P14D")
        if raw.get("severity") not in SEVERITIES:
            problems.append(f"{where}: severity must be one of {', '.join(SEVERITIES)}")
        for t in raw.get("tactics") or []:
            if t not in TACTICS:
                problems.append(f"{where}: {t!r} isn't a tactic this project uses")
        for t in raw.get("techniques") or []:
            if not re.fullmatch(r"T\d{4}", str(t)):
                problems.append(f"{where}: {t!r} isn't an ATT&CK technique ID (Sentinel takes the parent, like T1078)")
        for field in ("name", "description"):
            if not raw.get(field):
                problems.append(f"{where}: no {field}")
        query = kql.read_text().strip() if kql.exists() else ""
        for e in raw.get("entities") or []:
            if e.get("column") and e["column"] not in query:
                problems.append(f"{where}: entity column {e['column']!r} isn't in the query")
        rules.append(
            Rule(
                path.stem,
                str(raw.get("name")),
                str(raw.get("description")),
                str(kind),
                str(raw.get("severity")),
                tuple(raw.get("tactics") or []),
                tuple(raw.get("techniques") or []),
                tuple(raw.get("entities") or []),
                tuple(raw.get("group_by") or []),
                query,
                raw.get("frequency"),
                raw.get("period"),
            )
        )
    orphans = sorted(p.name for p in folder.glob("*.kql") if not p.with_suffix(".yaml").exists())
    if orphans:
        problems.append("queries without a rule file: " + ", ".join(orphans))
    if problems:
        raise RuleError(problems)
    return rules
