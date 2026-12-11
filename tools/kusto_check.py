"""CI only: every rule's KQL on the Kusto engine (the Kusto emulator), compared with its Python twin.

The same rows go into both: Kusto tables built from accessflow/tables.py, and accessflow/detect.py's functions.
For each rule the result rows must match (sets and lists aside, whose order isn't defined). Rows are dated
relative to now, because the rules use ago().

    docker run -d -e ACCEPT_EULA=Y -p 8080:8080 mcr.microsoft.com/azuredataexplorer/kustainer-linux:latest
    python tools/kusto_check.py http://127.0.0.1:8080
"""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from accessflow.detect import RULES  # noqa: E402
from accessflow.fakes import WORKFLOWS_APP  # noqa: E402
from accessflow.rules import load  # noqa: E402
from accessflow.tables import TABLES  # noqa: E402
from tests.fixtures import scenario  # noqa: E402

DB = "NetDefaultDB"


def kusto(base: str, csl: str, mgmt: bool = False) -> list[dict]:
    r = httpx.post(f"{base}/v1/rest/{'mgmt' if mgmt else 'query'}", json={"db": DB, "csl": csl}, timeout=120)
    r.raise_for_status()
    table = r.json()["Tables"][0]
    names = [c["ColumnName"] for c in table["Columns"]]
    return [dict(zip(names, row, strict=True)) for row in table["Rows"]]


def wait_until_up(base: str) -> None:
    for _ in range(90):
        try:
            kusto(base, "print 1")
            return
        except httpx.HTTPError:
            time.sleep(2)
    raise SystemExit("the Kusto emulator didn't start")


def iso(t: float) -> str:
    return datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def literal(value: object, kind: str) -> str:
    if value is None:
        return f"{kind}(null)"
    if kind == "datetime":
        return f"datetime({iso(float(value))})"  # type: ignore[arg-type]
    if kind == "dynamic":
        return f"dynamic({json.dumps(value)})"
    if kind == "real":
        return f"real({float(value)})"  # type: ignore[arg-type]
    return json.dumps(value)


def comparable(row: dict) -> tuple:
    """A result row without sets and lists, with times as whole seconds."""
    out = []
    for k in sorted(row):
        v = row[k]
        if isinstance(v, list | dict):
            continue
        if isinstance(v, str) and len(v) > 18 and v[4] == "-" and "T" in v:
            v = round(datetime.fromisoformat(v.replace("Z", "+00:00")).timestamp())
        elif isinstance(v, float):
            v = round(v)
        out.append((k, v))
    return tuple(out)


def main(base: str) -> int:
    wait_until_up(base)
    now = float(int(time.time()))
    rows = scenario(now)
    for table, columns in TABLES.items():
        schema = ", ".join(f"{n}:{k}" for n, k in columns)
        values = ",\n".join(", ".join(literal(r.get(n), k) for n, k in columns) for r in rows[table])
        kusto(base, f".set-or-replace {table} <| datatable({schema}) [\n{values}\n]", mgmt=True)
    failures = []
    for rule in load():
        query = rule.query.replace("{{workflows_app_id}}", WORKFLOWS_APP)
        got = sorted((comparable(r) for r in kusto(base, query)), key=repr)
        want = sorted((comparable(r) for r in RULES[rule.id](rows, now, WORKFLOWS_APP)), key=repr)
        print(f"{rule.id}: Kusto {len(got)} rows, Python {len(want)} rows")
        if got != want:
            failures.append(rule.id)
            print(f"  Kusto:  {got}\n  Python: {want}")
    if failures:
        print("Kusto and Python disagree on: " + ", ".join(failures))
        return 1
    print("Every rule's KQL agrees with its Python twin.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8080"))
