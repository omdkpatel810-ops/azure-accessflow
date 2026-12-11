from __future__ import annotations

from accessflow.engine.plan import Account, Step, plan
from accessflow.hr.records import DAY, Event, Record, apply
from accessflow.model import Desired, desired, left_at, next_change
from tests.test_hr import T0, hire


def worker(*extra: Event) -> Record:
    r = Record("E1")
    for e in (hire(), *extra):
        apply(r, e)
    return r


def test_stages(company) -> None:
    r = worker(Event("a", "E1", "leave-of-absence", T0 + 10 * DAY, T0), Event("b", "E1", "return-from-leave", T0 + 20 * DAY, T0), Event("l", "E1", "leave", T0 + 40 * DAY, T0))
    stage = lambda t: desired(company, r, t).stage  # noqa: E731
    assert [stage(t) for t in (T0 - 4 * DAY, T0 - DAY, T0, T0 + 15 * DAY, T0 + 25 * DAY, T0 + 41 * DAY, T0 + 71 * DAY)] == [
        "not started",
        "before day one",
        "employed",
        "on leave",
        "employed",
        "left",
        "deleted",
    ]
    d = desired(company, r, T0)
    assert d.enabled and d.groups == company.groups("sales-associate") and d.attributes["officeLocation"] == "Polo Park store" and d.attributes["employeeType"] == "Employee"
    assert not desired(company, r, T0 - DAY).groups and desired(company, None, T0).stage == "unknown to HR"
    assert desired(company, worker(Event("w", "E1", "withdraw", T0 - DAY, T0 - DAY)), T0).stage == "offer withdrawn"
    assert next_change(company, r, T0) == T0 + 10 * DAY and next_change(company, r, T0 + 71 * DAY) is None
    assert left_at(r, T0) is None and left_at(r, T0 + 50 * DAY) == T0 + 40 * DAY


def account(**kw) -> Account:
    base = {
        "id": "u1",
        "upn": "ana.roy@x",
        "enabled": True,
        "groups": frozenset({"app-pos-cashier", "app-finance-viewer"}),
        "attributes": {"jobTitle": "Sales associate"},
        "manager": "E9",
    }
    return Account(**(base | kw))


def test_removing_comes_first_and_sign_in_last() -> None:
    want = Desired(True, True, frozenset({"app-pos-cashier", "app-scheduling-staff"}), {"jobTitle": "Key holder"}, "E8")
    steps = [(s.action, s.target) for s in plan(account(enabled=False), want)]
    assert steps == [("remove-group", "app-finance-viewer"), ("update", "u1"), ("set-manager", "u1"), ("add-group", "app-scheduling-staff"), ("enable", "")]


def test_a_leaver_loses_everything_in_order() -> None:
    steps = plan(account(has_passes=True, credential="E1"), Desired(True, False, frozenset(), {"jobTitle": "Sales associate"}, "E9"))
    assert [s.action for s in steps] == ["disable", "revoke-sessions", "delete-passes", "remove-group", "remove-group", "revoke-credential"]
    assert all(s.removes_access for s in steps) and not Step("enable").removes_access


def test_new_and_gone_accounts() -> None:
    want = Desired(True, True, frozenset({"app-pos-cashier"}), {"givenName": "Ana"}, "E9")
    assert [s.action for s in plan(None, want)] == ["create", "set-manager", "add-group", "enable"]
    assert [s.action for s in plan(None, Desired(True, False, frozenset(), {"givenName": "Ana"}))] == ["create"]
    assert plan(None, Desired(False)) == []
    assert [s.action for s in plan(account(), Desired(False))] == ["disable", "revoke-sessions", "remove-group", "remove-group", "delete"]
    assert plan(account(groups=frozenset({"app-pos-cashier"})), Desired(True, True, frozenset({"app-pos-cashier"}), {"jobTitle": "Sales associate"}, "E9")) == []
