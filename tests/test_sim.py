from __future__ import annotations

import json
from dataclasses import replace

import pytest

from accessflow import __main__ as cli
from accessflow.azure_env import Missing, Settings, TokenAuth
from accessflow.engine.graph import GraphError
from accessflow.hr.people import at, generate
from accessflow.hr.records import DAY
from accessflow.sim import report
from accessflow.sim.year import Simulation, save, summary


@pytest.fixture(scope="module")
def six_weeks():
    """Six weeks of the year (with every kind of event the year has, moved into them), run for real."""
    from accessflow.company import load

    c = load()
    y = generate(c, 2027)
    end = y.start + 42 * DAY
    y = replace(
        y,
        end=end,
        attempts=[{**a, "at": y.start + 20 * DAY} for a in y.attempts[:2]] + [{**y.attempts[-1], "at": y.start + 21 * DAY, "backdated": True}],
        incidents=[{**i, "at": y.start + 30 * DAY} for i in y.incidents],
    )
    sim = Simulation(c, y, 2027, lose_notices=0.05)
    return sim, sim.run()


def test_six_weeks(six_weeks) -> None:
    _sim, r = six_weeks
    s = summary(r)
    assert s["leavers"]["count"] == s["leavers"]["done"] == s["leavers"]["within_15_min"] > 0
    assert s["hires"]["done"] == s["hires"]["count"] and s["graph"]["failures"] == 0
    assert s["log_rows"]["AccessFlow_CL"] > 12_000 and s["lost_notices"] >= 0
    assert s["onboarding"]["verified"] >= 1


def test_the_report_and_chart(six_weeks, tmp_path) -> None:
    _sim, r = six_weeks
    s = summary(r)
    save(r, s, tmp_path)
    rows = json.loads((tmp_path / "obligations.json").read_text())
    report.chart(rows, tmp_path / "year.png")
    assert (tmp_path / "year.png").stat().st_size > 10_000
    md = report.markdown(
        s,
        {"notice": 1},
        [
            {"at": at(2027, 8, 11, 14, 5), "name": "App access given by hand", "severity": "High", "Upn": "a@x", "Group": "app-x", "Actor": "it@x"},
            {"at": at(2027, 2, 1), "name": "x", "severity": "Medium", "WorkerId": "E1", "Actor": "it@x"},
        ],
    )
    assert "| 11 Aug 14:05 | App access given by hand | High | a@x (app-x, by it@x) |" in md and "E1 (by it@x)" in md


def test_failures_are_counted_not_fatal(six_weeks, monkeypatch) -> None:
    sim, _ = six_weeks

    def boom(*a, **k):
        raise GraphError(500, "x")

    monkeypatch.setattr(sim.wf, "reconcile", boom)
    monkeypatch.setattr(sim.wf, "sweep", boom)
    before = sim.stats["failures"]
    sim.reconcile("E1001", "test")
    sim.on_sweep(None)
    assert sim.stats["failures"] == before + 2


def test_onboarding_with_no_mail_or_a_bad_link(six_weeks, monkeypatch) -> None:
    sim, _ = six_weeks
    from accessflow.hr.records import Event

    sim.on_onboard(Event("x", "E9999", "hire", 0, 0, {"personal_email": "nobody@x"}))
    sim.mail.sent.append({"to": "nobody@x", "subject": "", "body": "token=E9999.1.bad end"})
    sim.on_onboard(Event("x", "E9999", "hire", 0, 0, {"personal_email": "nobody@x"}))


def test_the_command_line(monkeypatch, capsys, tmp_path) -> None:
    assert cli.main(["check"]) == 0 and "11 jobs, 6 apps, 13 groups; 6 rules" in capsys.readouterr().out
    assert cli.main(["render", "--check"]) == 0
    assert cli.main(["nonsense"]) == 2

    def broken():
        from accessflow.company import CompanyError

        raise CompanyError(["no jobs"])

    monkeypatch.setattr(cli, "load", broken)
    assert cli.main(["check"]) == 1


def test_the_year_command(monkeypatch, capsys, six_weeks) -> None:
    _sim, r = six_weeks
    from accessflow.company import ROOT
    from accessflow.sim import year as year_mod

    written = {}
    monkeypatch.setattr(year_mod.Simulation, "run", lambda self: r)
    monkeypatch.setattr(year_mod, "save", lambda r, s, out: (out.mkdir(parents=True, exist_ok=True), (out / "obligations.json").write_text("[]")))
    monkeypatch.setattr(report, "chart", lambda rows, path: written.update(chart=path.name))
    monkeypatch.setattr(report, "markdown", lambda s, cases, found: "md")
    monkeypatch.setattr("pathlib.Path.write_text", lambda self, text: written.update({self.name: len(text)}))
    assert cli.main(["year", "--seed", "2027"]) == 0
    assert written["chart"] == "year.png" and "alerts.json" in written and "leavers' access gone within 15 minutes" in capsys.readouterr().out
    _ = ROOT


def test_settings_and_tokens() -> None:
    s = Settings({"ACCESSFLOW_STORAGE": "st1", "ACCESSFLOW_REPLAY_BEGAN": "1000", "ACCESSFLOW_REPLAY_SPEED": "365"})
    assert s["STORAGE"] == "st1" and s.get("YEAR", "2027") == "2027"
    assert s.replay().now(1010) == at(2027, 1, 1, 0) + 3650
    with pytest.raises(Missing):
        s["DCE"]

    class Cred:
        calls = 0

        def get_token(self, scope):
            Cred.calls += 1
            return type("T", (), {"token": f"t-{scope}", "expires_on": 10**12})()

    import httpx

    auth = TokenAuth(Cred(), "https://graph.microsoft.com/.default")
    seen = []
    client = httpx.Client(auth=auth, transport=httpx.MockTransport(lambda r: seen.append(r.headers["Authorization"]) or httpx.Response(200)))
    client.get("https://graph.microsoft.com/v1.0/users")
    client.get("https://graph.microsoft.com/v1.0/users")
    assert seen == ["Bearer t-https://graph.microsoft.com/.default"] * 2 and Cred.calls == 1  # one token, reused


def test_the_simulations_edges(six_weeks) -> None:
    sim, _ = six_weeks
    from accessflow.hr.records import Event
    from accessflow.onboarding_page import PAGE
    from accessflow.tables import TABLES
    from tests.fixtures import scenario

    assert "one-time pass" in PAGE
    rows = scenario()
    assert all(set(n for n, _ in cols) >= set(rows[t][0]) - {"Table"} for t, cols in TABLES.items())
    sim.on_attempt({"worker": "E0000", "refresh_token": False, "at": sim.clock.now})  # nobody: refused
    sim.on_attempt({"worker": "E1001", "refresh_token": False, "at": sim.clock.now, "backdated": True})  # a backdated leaver's sign-in isn't a refusal
    sim.obligations.append(type(sim.obligations[0])("move", "E1001", sim.clock.now - 1, Event("m", "E1001", "move", 0, 0, {"job": "buyer"})))
    sim.check("E1001", "test")
    sim.obligations.append(type(sim.obligations[0])("leave", "E1001", sim.clock.now + 999, Event("l", "E1001", "leave", 0, 0, {})))
    sim.check("E1001", "test")  # not due yet: left alone
    assert sim.obligations[-1].done is None
    active = next(w for w in sim.hr.workers(sim.clock.now) if sim.graph.access(w)[0])
    sim.obligations.append(type(sim.obligations[0])("leave", active, sim.clock.now - 1, Event("l", active, "leave", 0, 0, {})))
    sim.check(active, "test")  # still has access: not done
    assert sim.obligations[-1].done is None


def test_a_mismatched_name_on_day_one(six_weeks, monkeypatch) -> None:
    sim, _ = six_weeks
    from accessflow.hr.records import Event

    worker = "E8888"
    sim.mail.sent.append({"to": "e8888@personal.example.com", "subject": "", "body": f"token={sim.onboarding.link(worker, sim.clock.now + 9999).split('token=')[1]} end"})
    monkeypatch.setattr(sim.y, "who", lambda w, t: ("Ana", "Nobody"))
    monkeypatch.setattr(sim.onboarding, "hr_record", lambda w: sim.hr.record("E1001", sim.clock.now))
    before = sim.stats["mismatch"]
    sim.on_onboard(Event("h", worker, "hire", 0, 0, {"personal_email": "e8888@personal.example.com"}))
    assert sim.stats["mismatch"] == before + 1
