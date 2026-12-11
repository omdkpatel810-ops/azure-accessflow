from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from accessflow import render
from accessflow.company import ROOT
from accessflow.detect import RULES, Window, _seconds, alerts
from accessflow.fakes import WORKFLOWS_APP
from accessflow.rules import RuleError, load
from tests import fixtures as fx


def ids(rule: str, rows=None, now: float = fx.NOW) -> list:
    return RULES[rule](rows or fx.scenario(), now, WORKFLOWS_APP)


def test_each_rule_on_rows_with_known_answers() -> None:
    assert ids("disabled-account-signin") == [{"UserPrincipalName": "amir.okafor@northwind.example.com", "Attempts": 2, "FirstSeen": fx.NOW - 60}]
    assert [r["WorkerId"] for r in ids("leaver-signed-in")] == ["E1002"]  # not E1003, rehired since
    assert [(r["Upn"], r["Actor"]) for r in ids("enabled-by-hand")] == [("grace.tremblay@northwind.example.com", fx.ADMIN)]
    assert [r["Group"] for r in ids("app-access-by-hand")] == ["app-finance-analyst"]
    assert [r["WorkerId"] for r in ids("leaver-overdue")] == ["E1004", "E1006"]
    assert ids("workflows-stopped") == [{"LastSweep": fx.NOW - 1500}]
    assert ids("workflows-stopped", now=fx.NOW - 1000) == []
    assert ids("workflows-stopped", fx.view()) == [{"LastSweep": None}]


def test_twins_cover_the_details() -> None:
    rows = fx.view(
        AccessFlow_CL=[
            fx.record("leaver-done", "E1", fx.NOW - 9, Upn="a@x", LeftAt=fx.NOW - 100, OutlivedSeconds=2.0),
            fx.record("leaver-done", "E1", fx.NOW - 5, Upn="a@x", LeftAt=fx.NOW - 50, OutlivedSeconds=1.0),
            fx.record("enable", "E1", fx.NOW - 300, Upn="a@x"),
            fx.record("enable", "E1", fx.NOW - 200, Upn="a@x"),
        ],
        SigninLogs=[
            fx.signin("a@x", "0", fx.NOW - 10),
            fx.signin("a@x", "0", fx.NOW - 20),
            fx.signin("a@x", "50126", fx.NOW - 30),
            fx.signin("b@x", "0", fx.NOW - 10),
            fx.signin("a@x", "50057", fx.NOW - 40),
            fx.signin("a@x", "50057", fx.NOW - 45),
        ],
        AuditLogs=[
            fx.audit("Update user", "a@x", by=fx.ADMIN, enabled=True, t=fx.NOW - 5),
            fx.audit("Update user", "a@x", by=fx.ADMIN, enabled=True, t=fx.NOW - 9),
            fx.audit("Add member to group", "a@x", by=fx.ADMIN, group="app-x", t=fx.NOW - 3),
            fx.audit("Add member to group", "a@x", by=fx.ADMIN, group="app-x", t=fx.NOW - 8),
            fx.audit("Delete user", "a@x", by=fx.ADMIN),
            {
                "TimeGenerated": fx.NOW,
                "OperationName": "Add member to group",
                "InitiatedBy": {"user": {"userPrincipalName": "x"}},
                "TargetResources": [{"userPrincipalName": "a@x"}],
                "Result": "success",
            },
        ],
    )
    assert ids("leaver-signed-in", rows)[0]["SignIns"] == 2
    assert ids("disabled-account-signin", rows)[0] == {"UserPrincipalName": "a@x", "Attempts": 2, "FirstSeen": fx.NOW - 45}
    assert ids("enabled-by-hand", rows)[0]["FirstSeen"] == fx.NOW - 9
    assert ids("app-access-by-hand", rows)[0]["FirstSeen"] == fx.NOW - 8
    rows = fx.view(
        AccessFlow_CL=[
            fx.record("leaver-expected", "E2", DueAt=fx.NOW - 3600),
            fx.record("leaver-expected", "E2", DueAt=fx.NOW - 7200),
            fx.record("leaver-done", "E2", fx.NOW - 3500, OutlivedSeconds=3.0, LeftAt=fx.NOW - 3600),
            fx.record("leaver-done", "E2", fx.NOW - 7100, OutlivedSeconds=2.0, LeftAt=fx.NOW - 7200),
        ]
    )
    assert ids("leaver-overdue", rows) == []


def test_alerts_over_time() -> None:
    rules = load()
    rows = fx.scenario()
    found = alerts(rules, rows, fx.NOW - 3 * 86400, fx.NOW, WORKFLOWS_APP)
    assert {a["rule"] for a in found} == {"disabled-account-signin", "leaver-signed-in", "enabled-by-hand", "app-access-by-hand", "leaver-overdue", "workflows-stopped"}
    assert len([a for a in found if a["rule"] == "disabled-account-signin"]) == 1  # the same entity alerts once
    assert _seconds("PT5M") == 300 and _seconds("P14D") == 14 * 86400
    assert len(Window(rows).between(fx.NOW - 120, fx.NOW)["SigninLogs"]) == 2


def test_rules_load_and_render(tmp_path: Path, capsys) -> None:
    rules = load()
    assert len(rules) == 6 and {r.kind for r in rules} == {"nrt", "scheduled"}
    assert rules[0].to_json()["query"]
    for f in ("company.yaml",):
        shutil.copy(ROOT / f, tmp_path / f)
    shutil.copytree(ROOT / "detections", tmp_path / "detections")
    assert render.main(["--check"], tmp_path) == 1 and "infra/company.json is out of date" in capsys.readouterr().err
    assert render.main([], tmp_path) == 0 and render.main(["--check"], tmp_path) == 0
    assert render.main(["--check"]) == 0  # the committed files are up to date


def test_ten_ways_to_get_a_rule_wrong(tmp_path: Path) -> None:
    (tmp_path / "x.yaml").write_text(
        "id: y\nkind: daily\nseverity: Urgent\ntactics: [Mischief]\ntechniques: [T1078.004]\nentities: [{type: Account, identifier: Name, column: Nope}]\n"
    )
    (tmp_path / "x.kql").write_text("T")
    (tmp_path / "s.yaml").write_text("id: s\nkind: scheduled\nfrequency: 5m\nseverity: Low\nname: n\ndescription: d\n")
    (tmp_path / "orphan.kql").write_text("T")
    with pytest.raises(RuleError) as e:
        load(tmp_path)
    got = "\n".join(e.value.problems)
    for expected in (
        "id must be 'x'",
        "kind must be nrt or scheduled",
        "severity must be one of",
        "'Mischief' isn't a tactic",
        "'T1078.004' isn't an ATT&CK technique",
        "x.yaml: no name",
        "x.yaml: no description",
        "entity column 'Nope' isn't in the query",
        "s.yaml: no s.kql beside it",
        "needs a frequency like",
        "needs a period like",
        "queries without a rule file: orphan.kql",
    ):
        assert expected in got, expected
