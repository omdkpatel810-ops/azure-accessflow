"""AccessFlow's command line.

python -m accessflow check              # company.yaml and detections/: every problem at once
python -m accessflow render [--check]   # infra/company.json and infra/rules.json (CI: --check)
python -m accessflow year [--seed N]    # milestones 1 to 4 in virtual time: results/year/, docs/year.png
"""

from __future__ import annotations

import json
import sys

from accessflow.company import ROOT, CompanyError, load
from accessflow.rules import RuleError
from accessflow.rules import load as load_rules


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        company, rules = load(), load_rules()
    except (CompanyError, RuleError) as e:
        print(e, file=sys.stderr)
        return 1
    if args[:1] == ["check"]:
        print(f"company.yaml is valid: {len(company.jobs)} jobs, {len(company.apps)} apps, {len(company.all_groups())} groups; {len(rules)} rules")
        return 0
    if args[:1] == ["render"]:
        from accessflow import render

        return render.main(args[1:])
    if args[:1] == ["year"]:
        return year(company, rules, int(args[args.index("--seed") + 1]) if "--seed" in args else 2027)
    print(__doc__, file=sys.stderr)
    return 2


def year(company, rules, seed: int) -> int:
    from accessflow.detect import alerts
    from accessflow.fakes import WORKFLOWS_APP
    from accessflow.hr.people import describe, generate
    from accessflow.sim import report
    from accessflow.sim.year import Simulation, save, summary

    y = generate(company, seed)
    r = Simulation(company, y, seed).run()
    s = summary(r)
    out = ROOT / "results" / "year"
    save(r, s, out)
    view = {
        "SigninLogs": [x for x in r.graph.signins if x["Table"] == "SigninLogs"],
        "AADNonInteractiveUserSignInLogs": [x for x in r.graph.signins if x["Table"] != "SigninLogs"],
        "AuditLogs": r.graph.audit,
        "AccessFlow_CL": r.audit.records,
    }
    found = sorted(alerts(rules, view, y.start, y.end, WORKFLOWS_APP), key=lambda a: a["at"])
    (out / "alerts.json").write_text(json.dumps(found, indent=1) + "\n")
    (out / "report.md").write_text(report.markdown(s, describe(y), found))
    report.chart(json.loads((out / "obligations.json").read_text()), ROOT / "docs" / "year.png")
    lv = s["leavers"]
    print(f"{lv['within_15_min']} of {lv['count']} leavers' access gone within 15 minutes (median {lv['median_s']} s, slowest {lv['slowest_s']} s); {len(found)} alerts")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
