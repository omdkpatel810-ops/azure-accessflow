"""Files written from company.yaml and detections/, checked in CI (`render --check`): infra/company.json and
infra/rules.json, Terraform's input."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from accessflow.company import ROOT, Company, load
from accessflow.rules import Rule
from accessflow.rules import load as load_rules


def files(company: Company, rules: list[Rule], root: Path = ROOT) -> dict[Path, str]:
    return {
        root / "infra" / "company.json": json.dumps(company.to_json(), indent=2) + "\n",
        root / "infra" / "rules.json": json.dumps([r.to_json() for r in rules], indent=2) + "\n",
    }


def main(argv: list[str], root: Path = ROOT) -> int:
    check = "--check" in argv
    stale = []
    for path, text in files(load(root / "company.yaml"), load_rules(root / "detections"), root).items():
        if not path.exists() or path.read_text() != text:
            stale.append(path)
            if not check:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
    for p in stale:
        print(f"{p.relative_to(root)} is out of date", file=sys.stderr if check else sys.stdout)
    return 1 if check and stale else 0
