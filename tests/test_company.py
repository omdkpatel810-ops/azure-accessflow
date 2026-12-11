from __future__ import annotations

import pytest

from accessflow.company import CompanyError, mail_nickname, parse


def problems(raw) -> list[str]:
    with pytest.raises(CompanyError) as e:
        parse(raw)
    return e.value.problems


def test_access_takes_the_highest_role(company, raw) -> None:
    assert company.access("store-manager") == {"pos": "manager", "scheduling": "manager", "inventory": "editor", "finance": "viewer", "hr-portal": "employee"}
    raw["jobs"]["controller"]["access"].append("finance/viewer")  # two roles in one app
    assert parse(raw).access("controller")["finance"] == "admin"
    assert company.groups("hr-partner") == {"app-hr-portal-partner", "app-payroll-clerk"}
    assert len(company.all_groups()) == 13 and company.stores == ["polo-park", "st-vital", "kildonan"]
    assert sum(company.headcount.values()) == 163


def test_to_json(company) -> None:
    j = company.to_json()
    assert j["apps"]["pos"] == {"name": "Point of Sale", "roles": {"cashier": "app-pos-cashier", "manager": "app-pos-manager"}} and j["rules"]["leaver_minutes"] == 15


def test_names() -> None:
    assert mail_nickname("Hélène", "D'Souza") == "helene.dsouza"
    assert mail_nickname("Jean-Luc", "Côté") == "jeanluc.cote"


def test_missing_sections(raw) -> None:
    del raw["jobs"]
    assert problems(raw) == ["no jobs"]


def test_every_problem_at_once(raw) -> None:
    del raw["locations"]["hq"]
    raw["upn_domain"] = "not a domain"
    raw["apps"]["pos"]["roles"] = []
    raw["apps"]["finance"]["roles"] = ["viewer", "viewer"]
    raw["jobs"]["buyer"]["at"] = "warehouse"
    raw["jobs"]["buyer"]["access"] = ["crm/user", "inventory/owner"]
    raw["jobs"]["it-support"]["title"] = ""
    raw["headcount"]["janitor"] = 2
    raw["headcount"]["buyer"] = -1
    raw["headcount"]["store-manager"] = 1
    raw["rules"]["leaver_minutes"] = 0
    raw["rules"]["timer_max_days"] = 30
    got = "\n".join(problems(raw))
    for expected in (
        "there must be an hq",
        "upn_domain: 'not a domain'",
        "apps.pos: no roles",
        "apps.finance: a role is listed twice",
        "jobs.buyer.at: store or hq",
        "'crm/user' names an app that isn't in apps",
        "'inventory/owner' names a role inventory doesn't have",
        "jobs.buyer.access: a job with no access",
        "jobs.it-support.title: missing",
        "headcount.janitor: no such job",
        "headcount.buyer: -1",
        "every store needs a manager",
        "rules.leaver_minutes: 0",
        "a queue message can be hidden for at most 7 days",
    ):
        assert expected in got, expected
