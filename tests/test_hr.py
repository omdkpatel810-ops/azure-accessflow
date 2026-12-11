from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from accessflow.hr.api import HRClient, Replay, app
from accessflow.hr.people import TZ, at, describe, generate, year_days
from accessflow.hr.records import DAY, HR, Event, Record, apply, from_view, view

T0 = 1_800_000_000.0


def hire(worker="E1", t=T0, entered=T0 - 7 * DAY, **kw) -> Event:
    data = {"job": "sales-associate", "location": "polo-park", "manager": None, "preferred": "Ana", "surname": "Roy", "personal_email": "e1@personal.example.com"} | kw
    return Event(f"h-{worker}-{t}", worker, "hire", t, entered, data)


def test_a_workers_history() -> None:
    r = Record("E1")
    for e in (
        hire(),
        Event("m", "E1", "move", T0 + 10 * DAY, T0, {"job": "key-holder", "location": "st-vital", "manager": "E9"}),
        Event("n", "E1", "rename", T0 + 20 * DAY, T0, {"preferred": "Ana", "surname": "Côté"}),
        Event("a", "E1", "leave-of-absence", T0 + 30 * DAY, T0),
        Event("b", "E1", "return-from-leave", T0 + 40 * DAY, T0),
        Event("l", "E1", "leave", T0 + 50 * DAY, T0 + 52 * DAY),
    ):
        apply(r, e)
    assert r.job_at(T0 - DAY) == ("sales-associate", "polo-park", None)  # before it all: the first
    assert r.job_at(T0 + 15 * DAY) == ("key-holder", "st-vital", "E9")
    assert r.name_at(T0 + 25 * DAY) == ("Ana", "Côté")
    assert r.absent_at(T0 + 35 * DAY) and not r.absent_at(T0 + 45 * DAY)
    assert r.period_at(T0 - 4 * DAY, lead=3 * DAY) is None and r.period_at(T0 - 2 * DAY, lead=3 * DAY).start == T0
    assert r.periods[0].end == T0 + 50 * DAY and r.periods[0].end_entered == T0 + 52 * DAY
    assert from_view(view(r, T0)).periods == r.periods
    assert len(r.transitions(3 * DAY, 30 * DAY)) == 8


def test_withdrawn_offer_and_open_leave() -> None:
    r = Record("E2")
    apply(r, hire("E2"))
    apply(r, Event("w", "E2", "withdraw", T0 - DAY, T0 - DAY))
    apply(r, Event("a", "E2", "leave-of-absence", T0, T0))
    assert r.periods[0].withdrawn and r.period_at(T0) is None and r.absent_at(T0 + 999 * DAY)


def test_hr_knows_only_what_it_entered() -> None:
    events = [hire("E1"), hire("E2", entered=T0 + DAY), Event("l", "E1", "leave", T0 + 3 * DAY, T0 + 5 * DAY)]
    hr = HR(events)
    assert hr.workers(T0) == ["E1"] and hr.record("E2", T0) is None
    assert hr.record("E1", T0 + 4 * DAY).periods[0].end is None  # left, but HR doesn't know yet
    assert [e.id for e in hr.entered(T0, T0 + 6 * DAY)] == [events[1].id, "l"]
    assert hr.due(T0 + 2 * DAY, T0 + 6 * DAY) == ["E1"]  # its leaving at day 3, known by day 6
    with pytest.raises(ValueError):
        hr.advance(T0)


def test_the_api_and_its_client() -> None:
    hr = HR([hire("E1"), Event("l", "E1", "leave", T0 + 3 * DAY, T0 + DAY)])
    now = [T0]
    client = HRClient(TestClient(app(hr, lambda: now[0])))
    assert client.workers() == ["E1"] and client.record("E1").job_at(T0)[0] == "sales-associate"
    assert client.record("E9") is None
    now[0] = T0 + 4 * DAY
    assert client.entered(T0, T0 + 9 * DAY) == ["E1"]  # capped at HR's now
    assert client.due(T0 + DAY, T0 + 9 * DAY) == ["E1"]
    assert Replay(T0, 1000.0, 365).now(1010.0) == T0 + 3650


def test_the_year() -> None:
    from accessflow.company import load

    c = load()
    y = generate(c, seed=2027)
    assert generate(c, seed=2027).events == y.events  # the same seed, the same year
    counts = describe(y)
    assert counts["notice"] == 36 and counts["let go"] == 3 and counts["backdated"] == 3 and counts["typo"] == 3 and counts["withdrawn"] == 3
    assert counts["returner within a month"] == 2 and counts["returner later"] == 2
    assert len(HR(y.events).workers(y.start)) == 163
    renamed = y.cases["rename"][0]
    assert y.who(renamed, y.start - DAY) != y.who(renamed, y.end)
    assert len(y.attempts) == 15 and len(y.incidents) == 2
    assert len(year_days(y)) == 365 and at(2027, 7, 1, 9) - at(2027, 7, 1, 8) == 3600 and str(TZ) == "America/Winnipeg"
