from __future__ import annotations

import httpx
import pytest

from accessflow.engine.graph import Graph, GraphError
from accessflow.fakes import REPLICATION_S


def attrs(eid="E1", given="Ana", surname="Roy") -> dict[str, str]:
    return {
        "displayName": f"{given} {surname}",
        "givenName": given,
        "surname": surname,
        "jobTitle": "Sales associate",
        "department": "Stores",
        "officeLocation": "Polo Park store",
        "employeeId": eid,
        "employeeType": "Employee",
    }


def test_an_account_from_creation_to_deletion(graph, fake, clock) -> None:
    upn = graph.free_upn("ana.roy")
    uid = graph.create(attrs(), upn)
    assert graph.account("E1") is None  # not visible for a few seconds
    graph.add_member("app-pos-cashier", uid, fresh=True)  # retries the "not found" until it's there
    graph.add_member("app-pos-cashier", uid)  # already a member: fine
    graph.update(uid, {"accountEnabled": True})
    clock.advance(REPLICATION_S)
    a = graph.account("E1")
    assert a.upn == "ana.roy@northwind.example.com" and a.enabled and a.groups == {"app-pos-cashier"} and not a.has_passes
    secret = graph.new_pass(uid)
    assert len(secret) == 12 and graph.account("E1").has_passes
    graph.delete_passes(uid)
    graph.remove_member("app-pos-cashier", uid)
    graph.remove_member("app-pos-cashier", uid)  # already gone: fine
    graph.revoke_sessions(uid)
    graph.delete(uid)
    graph.delete(uid)  # already deleted: fine
    assert graph.free_upn("ana.roy") == "ana.roy2@northwind.example.com"  # a deleted name is kept for 30 days
    assert graph.requests > 10 and graph.retries >= 1
    ops = [r["OperationName"] for r in fake.audit]
    assert ops[:2] == ["Add user", "Add member to group"] and "Delete user" in ops


def test_managers(graph, clock) -> None:
    boss = graph.create(attrs("E9", "Wei", "Chen"), graph.free_upn("wei.chen"))
    uid = graph.create(attrs(), graph.free_upn("ana.roy"))
    graph.set_manager(uid, boss, fresh=True)
    clock.advance(REPLICATION_S)
    assert graph.account("E1").manager == "E9"
    graph.set_manager(uid, None)
    assert graph.account("E1").manager is None


def test_throttling_is_retried(fake, clock, company) -> None:
    responses = iter([httpx.Response(429, headers={"Retry-After": "3"}), httpx.Response(503), httpx.Response(200, json={"value": []})])
    g = Graph(httpx.Client(transport=httpx.MockTransport(lambda r: next(responses))), "au", company.upn_domain, sleep=clock.sleep)
    start = clock.now
    assert g.pages("/users") == []
    assert g.retries == 2 and clock.now - start == 3 + 4  # Retry-After, then 2 ** 2


def test_giving_up(clock, company) -> None:
    g = Graph(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(429))), "au", company.upn_domain, sleep=clock.sleep, tries=3)
    with pytest.raises(GraphError, match="429"):
        g.call("GET", "/users")
    g = Graph(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(403, json={"error": "no"}))), "au", company.upn_domain, sleep=clock.sleep)
    with pytest.raises(GraphError) as e:
        g.call("PATCH", "/users/x", {})
    assert e.value.status == 403


def test_pages(fake, graph) -> None:
    for i in range(150):
        fake.create({"userPrincipalName": f"p{i}@x", "accountEnabled": False, "employeeId": f"P{i}"})
    assert len(graph.admin_unit_members()) == 150  # two pages


def test_the_unit_fences_the_workflows_in(graph, fake, clock) -> None:
    outsider = fake.create({"userPrincipalName": "admin@x", "accountEnabled": True, "employeeId": "A1"})
    outsider.in_unit = False
    clock.advance(REPLICATION_S)
    with pytest.raises(GraphError) as e:
        graph.update(outsider.id, {"accountEnabled": False})
    assert e.value.status == 403
    with pytest.raises(GraphError):
        graph.add_member("app-payroll-admin", outsider.id)


def test_unknown_paths_are_not_found(graph, clock) -> None:
    with pytest.raises(GraphError) as e:
        graph.call("GET", "/me/drive")
    assert e.value.status == 404
    uid = graph.create(attrs(), graph.free_upn("ana.roy"))
    clock.advance(REPLICATION_S)
    assert graph.call("DELETE", f"/users/{uid}/authentication/temporaryAccessPassMethods/stale", ok=(404,)) is None
    with pytest.raises(GraphError):
        graph.call("GET", f"/users/{uid}/photo")
