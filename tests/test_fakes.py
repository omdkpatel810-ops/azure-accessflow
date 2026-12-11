from __future__ import annotations

import httpx

from accessflow.engine.verifiedid import VerifiedID, index_hash
from accessflow.fakes import FakeVerifiedID


def test_sign_ins_as_entra_answers_them(fake, clock) -> None:
    u = fake.create({"userPrincipalName": "ana@x", "accountEnabled": True, "employeeId": "E1"})
    assert fake.sign_in("E1") == "0" and fake.sign_in("E9") == "50034"
    u.revoked_at = clock.now
    assert fake.sign_in("E1", refresh_token=True, token_issued=clock.now - 10) == "50173"
    u.enabled = False
    assert fake.sign_in("E1", refresh_token=True) == "50057"
    assert [s["Table"] for s in fake.signins] == ["SigninLogs", "SigninLogs", "AADNonInteractiveUserSignInLogs", "AADNonInteractiveUserSignInLogs"]


def test_admins_and_what_people_can_do(fake) -> None:
    fake.create({"userPrincipalName": "ana@x", "accountEnabled": False, "employeeId": "E1"})
    fake.admin_enable("E1", "it@x")
    fake.admin_add("E1", "app-payroll-admin", "it@x")
    fake.admin_enable("E9", "it@x")  # nobody: nothing happens
    fake.admin_add("E9", "app-payroll-admin", "it@x")
    assert fake.access("E1") == (True, {"app-payroll-admin"}) and fake.access("E9") == (False, set())
    assert [a["InitiatedBy"] for a in fake.audit[-2:]] == [{"user": {"userPrincipalName": "it@x"}}] * 2


def test_throttling_happens(company, clock) -> None:
    from accessflow.fakes import FakeGraph

    f = FakeGraph(clock, company.all_groups(), throttle=1.0)
    assert f.handle(httpx.Request("GET", "https://graph.microsoft.com/v1.0/users")).status_code == 429


def test_verified_id() -> None:
    f = FakeVerifiedID()
    vid = VerifiedID(httpx.Client(transport=f.transport()), "did:web:n", "contract", ["did:web:idcheck"], "https://w/api/verifiedid", "key")
    check = vid.identity_check("check:E1")
    assert f.request(check["requestId"])["requestedCredentials"][0]["acceptedIssuers"] == ["did:web:idcheck"]
    assert f.request(check["requestId"])["callback"]["headers"] == {"api-key": "key"}
    offer = vid.offer_employee_credential("credential:E1", {"employeeId": "E1"})
    assert f.request(offer["requestId"])["claims"] == {"employeeId": "E1"}
    f.issued("c1", {"employeeId": "E1"}, index_hash("contract", "E1"))
    f.issued("c2", {"employeeId": "E2"}, index_hash("contract", "E2"))
    assert vid.revoke("E1") == 1 and vid.revoke("E1") == 0  # once revoked, nothing more to do
    assert f.credentials["c1"]["revoked"] and not f.credentials["c2"]["revoked"]
    assert f.handle(httpx.Request("GET", "https://verifiedid.did.msidentity.com/v1.0/nowhere")).status_code == 404
