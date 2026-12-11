from __future__ import annotations

import httpx
import pytest

from accessflow.engine.graph import Graph
from accessflow.engine.onboarding import Onboarding
from accessflow.engine.stores import MemoryAudit, MemoryMailbox, MemoryState, MemoryTimers
from accessflow.engine.verifiedid import VerifiedID, index_hash
from accessflow.engine.workflows import Workflows
from accessflow.fakes import REPLICATION_S, Clock, FakeGraph, FakeVerifiedID
from accessflow.hr.records import DAY, HR, Event
from accessflow.sim.year import SimHR
from tests.test_hr import T0, hire


class World:
    """The workflows over a few HR events, against the stand-ins, on a virtual clock."""

    def __init__(self, company, events: list[Event], start: float = T0 - 10 * DAY) -> None:
        self.clock = Clock(start)
        self.hr = HR(events)
        self.fake = FakeGraph(self.clock, company.all_groups(), throttle=0.0)
        self.vid = FakeVerifiedID()
        self.graph = Graph(httpx.Client(transport=self.fake.transport()), self.fake.admin_unit, company.upn_domain, sleep=self.clock.sleep)
        self.timers, self.state, self.audit, self.mail = MemoryTimers(), MemoryState(), MemoryAudit(), MemoryMailbox()
        vid = VerifiedID(httpx.Client(transport=self.vid.transport()), "did:web:n", "contract", ["did:web:id"], "https://w/api/verifiedid", "k")
        self.onboarding = Onboarding(b"key", "https://w/api", vid, self.graph, self.state, self.audit, self.mail, SimHR(self.hr, self.clock).record, self.clock)
        self.wf = Workflows(company, SimHR(self.hr, self.clock), self.graph, self.timers, self.state, self.audit, self.mail, self.clock, self.onboarding.link, vid.revoke)

    def at(self, t: float) -> None:
        self.clock.now = t

    def run(self, worker: str = "E1", reason: str = "test") -> list[str]:
        out = [s.action for s in self.wf.reconcile(worker, reason)]
        self.clock.advance(REPLICATION_S)
        return out

    def actions(self, action: str) -> list[dict]:
        return [r for r in self.audit.records if r["Action"] == action]


def test_a_hire_from_hrs_entry_to_day_one(company) -> None:
    w = World(company, [hire()])
    w.at(T0 - 7 * DAY)
    assert w.run() == []  # too early for an account
    assert w.timers.pending[-1][0] == T0 - 3 * DAY  # a timer for when it's due
    w.at(T0 - 3 * DAY)
    assert w.run() == ["create"]
    assert w.fake.access("E1") == (False, set())
    assert "token=" in w.mail.sent[0]["body"] and w.mail.sent[0]["to"] == "e1@personal.example.com"
    w.at(T0)
    assert w.run() == ["add-group", "add-group", "add-group", "enable"]
    assert w.fake.access("E1") == (True, company.groups("sales-associate"))
    assert w.run() == []  # nothing more to do


def test_names_already_taken(company) -> None:
    w = World(company, [hire("E1"), hire("E2")], start=T0)
    w.run("E1")
    w.run("E2")
    assert sorted(u.upn for u in w.fake.users.values()) == ["ana.roy2@northwind.example.com", "ana.roy@northwind.example.com"]


def test_a_mover_loses_the_old_job_and_gains_the_new(company) -> None:
    move = Event("m", "E1", "move", T0 + 10 * DAY, T0 + DAY, {"job": "buyer", "location": "hq", "manager": None})
    w = World(company, [hire(), move], start=T0)
    w.run()
    w.at(T0 + 10 * DAY)
    steps = w.run()
    assert steps.index("remove-group") < steps.index("add-group")
    assert w.fake.access("E1") == (True, company.groups("buyer"))
    assert w.fake.find("E1").attributes["officeLocation"] == "Head office"


def test_a_leaver_and_their_deletion(company) -> None:
    w = World(company, [hire(), Event("l", "E1", "leave", T0 + 20 * DAY, T0 + 5 * DAY, {"reason": "notice"})], start=T0)
    w.run()
    w.state.put("worker:E1", {**w.state.get("worker:E1"), "credential": True})
    w.vid.issued("c1", {"employeeId": "E1"}, index_hash("contract", "E1"))
    w.graph.new_pass(w.fake.find("E1").id)
    w.at(T0 + 6 * DAY)
    w.run()
    assert w.actions("leaver-expected")[0]["DueAt"] == T0 + 20 * DAY
    w.at(T0 + 20 * DAY)
    steps = w.run()
    assert steps == ["disable", "revoke-sessions", "delete-passes", "remove-group", "remove-group", "remove-group", "revoke-credential"]
    done = w.actions("leaver-done")[0]
    assert done["OutlivedSeconds"] < 5 and done["Upn"] == "ana.roy@northwind.example.com" and w.vid.credentials["c1"]["revoked"]
    w.fake.admin_enable("E1", "it@x")  # someone turns it back on by hand
    w.run(reason="nightly")
    assert w.actions("access-removed-again") and len(w.actions("leaver-done")) == 1
    w.at(T0 + 50 * DAY)
    assert w.run() == ["delete"] and w.fake.find("E1") is None


def test_a_backdated_leaver_is_done_as_soon_as_hr_enters_it(company) -> None:
    w = World(company, [hire(), Event("l", "E1", "leave", T0 + 20 * DAY, T0 + 23 * DAY, {"reason": "backdated"})], start=T0)
    w.run()
    w.at(T0 + 22 * DAY)
    assert w.run() == []  # HR doesn't know yet
    w.at(T0 + 23 * DAY + 30)
    assert w.run()[0] == "disable"
    assert w.actions("leaver-done")[0]["OutlivedSeconds"] < 40  # counted from HR's entry, not the day they left


def test_withdrawn_offers_and_people_hr_never_heard_of(company) -> None:
    w = World(company, [hire(), Event("w", "E1", "withdraw", T0 - DAY, T0 - DAY)], start=T0 - 2 * DAY)
    w.run()
    w.at(T0 - DAY + 60)
    assert w.run() == ["delete"]
    w.fake.create({"userPrincipalName": "ghost@x", "accountEnabled": True, "employeeId": "E77"})
    w.clock.advance(REPLICATION_S)
    assert w.wf.nightly() == 2  # E1, and the orphan E77
    assert w.fake.find("E77") is None


def test_the_sweep(company) -> None:
    w = World(company, [hire(entered=T0 - DAY)], start=T0 - 2 * DAY)
    w.wf.sweep()
    assert w.fake.find("E1") is None
    w.at(T0 + 60)
    assert w.wf.sweep() == ["E1"]
    assert w.actions("sweep")[-1]["Target"] == "1" and w.state.get("sweep")["at"] == T0 + 60
    assert not w.timers.take(T0 + 30 * DAY)  # employed, with nothing ahead: no timer


def test_a_far_off_change_gets_a_re_arm_timer(company) -> None:
    w = World(company, [hire(t=T0 + 30 * DAY, entered=T0)], start=T0)
    w.run()
    ((due, worker, reason),) = w.timers.pending
    assert (worker, reason) == ("E1", "re-arm") and abs(due - (T0 + 7 * DAY)) < 5  # 7 days from when the run finished


def test_day_one_with_verified_id(company) -> None:
    w = World(company, [hire()], start=T0 - 3 * DAY)
    w.run()
    token = w.mail.sent[0]["body"].split("token=")[1].split(" ")[0]
    req = w.onboarding.start(token)
    state = w.vid.request(req["requestId"])["callback"]["state"]
    assert w.onboarding.poll(token) == {"status": "waiting"}
    assert w.onboarding.callback(
        {"state": state, "requestStatus": "presentation_verified", "verifiedCredentialsData": [{"claims": {"firstName": "Ana", "lastName": "ROY"}}]}, "k", "k"
    )
    assert w.onboarding.poll(token) == {"status": "waiting"}  # verified, but day one hasn't started
    w.at(T0)
    w.run()
    shown = w.onboarding.poll(token)
    assert shown["status"] == "pass" and len(shown["pass"]) == 12
    assert w.onboarding.poll(token) == {"status": "done"}  # shown once
    assert not any(shown["pass"] in str(r) for r in w.audit.records)  # never logged
    offer = w.onboarding.offer_credential(token)
    assert w.onboarding.callback({"state": w.vid.request(offer["requestId"])["callback"]["state"], "requestStatus": "issuance_successful"}, "k", "k")
    assert w.state.get("worker:E1")["credential"]


def test_a_name_that_doesnt_match_goes_to_hr(company) -> None:
    w = World(company, [hire()], start=T0)
    w.run()
    token = w.mail.sent[0]["body"].split("token=")[1].split(" ")[0]
    state = w.vid.request(w.onboarding.start(token)["requestId"])["callback"]["state"]
    w.onboarding.callback({"state": state, "requestStatus": "presentation_verified", "verifiedCredentialsData": [{"claims": {"lastName": "Rey"}}]}, "k", "k")
    assert w.onboarding.poll(token) == {"status": "mismatch"}
    assert w.mail.sent[-1]["to"] == "hr@northwind.example.com" and "'Rey'" in w.mail.sent[-1]["body"]


@pytest.mark.parametrize(
    "token",
    ["nonsense", "E1.9999999999.forged", "E1.1.x"],
)
def test_forged_and_stray_links(company, token) -> None:
    w = World(company, [hire()], start=T0)
    assert w.onboarding.start(token) is None and w.onboarding.poll(token) is None and w.onboarding.offer_credential(token) is None


def test_expired_links_and_stray_callbacks(company) -> None:
    w = World(company, [hire()], start=T0)
    link = w.onboarding.link("E1", T0 + 60).split("token=")[1]
    assert w.onboarding.worker_for(link) == "E1"
    w.at(T0 + 61)
    assert w.onboarding.worker_for(link) is None
    good = {"state": "check:E1", "requestStatus": "presentation_verified", "verifiedCredentialsData": [{"claims": {"lastName": "Roy"}}]}
    assert not w.onboarding.callback(good, "wrong", "k")
    assert not w.onboarding.callback({"state": "check:E9", "requestStatus": "presentation_verified", "verifiedCredentialsData": [{"claims": {}}]}, "k", "k")
    assert not w.onboarding.callback({"state": "check:E1", "requestStatus": "request_retrieved"}, "k", "k")
    assert w.onboarding.offer_credential(w.onboarding.link("E9", T0 + 999).split("token=")[1]) is None
