"""A year at Northwind Outfitters: 163 people on 1 January, then hires, moves and leavers, including the cases
where access workflows usually go wrong. The same seed always gives the same year.

Besides HR's events, the year holds what people do that HR doesn't record: who they really are (three hires'
surnames are mistyped in HR), leavers trying their old accounts, and two admins changing access by hand.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from accessflow.company import Company
from accessflow.hr.records import DAY, Event

TZ = ZoneInfo("America/Winnipeg")
GIVEN = ["Hélène", "Amir", "Priya", "Jean-Luc", "Siobhán", "Mateo", "Aisha", "Noah", "Chloé", "Wei", "Olivia", "Arjun", "Zoë", "Liam", "Fatima", "Émile",
         "Grace", "Kwame", "Ana", "Benoît", "Mei", "Lucas", "Inès", "Dev", "Sofia", "Oskar", "Nadia", "Ravi", "Léa", "Tomás", "Hana", "Ethan"]  # fmt: skip
SURNAMES = ["D'Souza", "Tremblay", "Nguyen", "Okafor", "Bélanger", "Singh", "Kowalski", "Martin", "O'Brien", "Gagnon", "Chen", "Patel", "Roy", "Ahmed",
            "Côté", "Smith", "Wong", "Lévesque", "Kim", "Fraser", "Mensah", "Dubois", "Haddad", "Bouchard", "Li", "MacDonald", "Sato", "Morin"]  # fmt: skip


def at(year: int, month: int, day: int, hour: int = 9, minute: int = 0) -> float:
    """A Winnipeg wall-clock time, as a timestamp."""
    return datetime(year, month, day, hour, minute, tzinfo=TZ).timestamp()


@dataclass
class Year:
    start: float
    end: float
    events: list[Event]
    identity: dict[str, list[tuple[float, str, str]]]  # worker -> [(from, given name, surname)] as their ID says

    def who(self, worker: str, t: float) -> tuple[str, str]:
        """A worker's name as their ID says at t (a name change changes it)."""
        current = [i for i in self.identity[worker] if i[0] <= t] or self.identity[worker][:1]
        return current[-1][1], current[-1][2]

    attempts: list[dict[str, Any]] = field(default_factory=list)  # leavers trying their old account
    incidents: list[dict[str, Any]] = field(default_factory=list)  # access changed by hand
    cases: dict[str, list[str]] = field(default_factory=dict)  # which workers are which tricky case


class Generator:
    def __init__(self, company: Company, seed: int, year: int) -> None:
        self.c, self.rng, self.year = company, random.Random(seed), year
        self.events: list[Event] = []
        self.identity: dict[str, list[tuple[float, str, str]]] = {}
        self.staff: dict[str, dict[str, Any]] = {}  # worker -> {job, location, active, start}
        self.cases: dict[str, list[str]] = {}
        self.next_id = 1001

    # --- helpers ------------------------------------------------------------------------------------------------

    def event(self, worker: str, kind: str, effective: float, entered: float, **data: Any) -> Event:
        e = Event(f"ev-{len(self.events) + 1:04d}", worker, kind, effective, entered, data)
        self.events.append(e)
        if worker in self.staff:
            self.staff[worker]["last"] = max(self.staff[worker].get("last", 0.0), effective)
        return e

    def case(self, name: str, worker: str) -> None:
        self.cases.setdefault(name, []).append(worker)

    def person(self) -> tuple[str, str, str]:
        given, surname = self.rng.choice(GIVEN), self.rng.choice(SURNAMES)
        worker = f"E{self.next_id}"
        self.next_id += 1
        self.identity[worker] = [(-1e18, given, surname)]
        return worker, given, surname

    def manager_for(self, job: str, location: str, exclude: str | None = None) -> str | None:
        if self.c.jobs[job].at == "store":
            want = "store-manager"
            pool = [w for w, s in self.staff.items() if s["active"] and s["job"] == want and s["location"] == location and w != exclude]
        else:
            dept = self.c.jobs[job].department
            heads = {"Finance": "controller", "People": "hr-partner", "Merchandising": "buyer", "IT": "it-support"}
            pool = [w for w, s in self.staff.items() if s["active"] and s["job"] == heads[dept] and w != exclude]
        return pool[0] if pool else None

    def workday(self, month: int | None = None, after: float | None = None) -> datetime:
        while True:
            m = month or self.rng.randint(1, 12)
            d = datetime(self.year, m, self.rng.randint(1, 28), tzinfo=TZ)
            if d.weekday() < 5 and (after is None or d.timestamp() > after):
                return d

    def hire(self, job: str, start: float, entered: float, location: str | None = None, typo: bool = False, worker: str | None = None) -> str:
        if worker is None:
            worker, given, surname = self.person()
        else:
            _, given, surname = max(i for i in self.identity[worker] if i[0] <= start)
        location = location or (self.rng.choice(self.c.stores) if self.c.jobs[job].at == "store" else "hq")
        hr_surname = surname[:-1] + ("e" if surname[-1] != "e" else "a") if typo else surname
        self.event(
            worker,
            "hire",
            start,
            entered,
            job=job,
            location=location,
            manager=self.manager_for(job, location),
            preferred=given,
            surname=hr_surname,
            personal_email=f"{worker.lower()}@personal.example.com",
            contractor=self.c.jobs[job].contractor,
        )
        self.staff[worker] = {**self.staff.get(worker, {}), "job": job, "location": location, "active": True, "start": start, "last": start}
        return worker

    def leave(self, worker: str, effective: float, entered: float, reason: str) -> None:
        self.event(worker, "leave", effective, entered, reason=reason)
        self.staff[worker]["active"] = False
        self.staff[worker]["left"] = effective

    def pick(self, pred: Any, when: float) -> str:
        """Someone working here at `when`, with nothing about them already planned after it."""
        pool = [w for w, s in self.staff.items() if s["active"] and s["start"] < when - 14 * DAY and s["last"] < when and pred(w, s)]
        return self.rng.choice(pool)

    # --- the year ----------------------------------------------------------------------------------------------

    def build(self) -> Year:
        y, rng, c = self.year, self.rng, self.c
        start, end = at(y, 1, 1, 0), at(y + 1, 1, 1, 0)
        # Everyone already here on 1 January: managers first, so the others have someone to report to.
        order = sorted(c.headcount, key=lambda j: j not in ("store-manager", "controller", "hr-partner", "buyer", "it-support"))
        stores = iter(c.stores * 100)
        for job in order:
            for _ in range(c.headcount[job]):
                hired = at(rng.randint(y - 10, y - 1), rng.randint(1, 12), rng.randint(1, 28))
                location = next(stores) if job == "store-manager" else None
                self.hire(job, hired, hired - 7 * DAY, location=location)
        self.case("starting staff", "all")
        shop = lambda w, s: c.jobs[s["job"]].at == "store" and s["job"] not in ("store-manager",)  # noqa: E731

        # Leavers who gave notice, entered one to two weeks ahead, leaving at the end of a working day.
        for _ in range(36):
            d = self.workday()
            eff = d.replace(hour=17).timestamp()
            w = self.pick(lambda w, s: s["job"] not in ("store-manager", "controller", "seasonal-associate"), eff)
            self.leave(w, eff, eff - rng.randint(7, 14) * DAY, "notice")
            self.case("notice", w)
            if rng.random() < 0.95:  # most are replaced
                job = self.staff[w]["job"]
                self.hire(job, eff + rng.randint(3, 14) * DAY, eff - rng.randint(1, 6) * DAY, location=self.staff[w]["location"])
        # People let go on the spot, entered that moment.
        for _ in range(3):
            d = self.workday()
            eff = d.replace(hour=rng.randint(10, 15), minute=rng.randint(0, 59)).timestamp()
            w = self.pick(shop, eff)
            self.leave(w, eff, eff, "let go")
            self.case("let go", w)
        # Leavers HR entered days after they'd gone ("the manager forgot to tell HR").
        for _ in range(3):
            d = self.workday()
            eff = d.replace(hour=17).timestamp()
            w = self.pick(shop, eff)
            self.leave(w, eff, eff + rng.randint(2, 5) * DAY + 3600, "backdated")
            self.case("backdated", w)
        # Hires entered after they started.
        for _ in range(2):
            d = self.workday()
            st = d.replace(hour=9).timestamp()
            w = self.hire("sales-associate", st, st + rng.randint(2, 30) * 3600)
            self.case("late hire", w)
        # Job offers withdrawn after the account already existed (inside the 3 days before the start).
        for _ in range(3):
            d = self.workday()
            st = d.replace(hour=9).timestamp()
            w = self.hire("sales-associate", st, st - 10 * DAY)
            self.event(w, "withdraw", st - rng.randint(1, 2) * DAY, st - rng.randint(1, 2) * DAY - 3600)
            self.staff[w]["active"] = False
            self.case("withdrawn", w)
        # Name typos: three hires whose surname HR typed wrong, so their ID won't match.
        for _ in range(3):
            d = self.workday()
            st = d.replace(hour=9).timestamp()
            w = self.hire("sales-associate", st, st - 9 * DAY, typo=True)
            self.case("typo", w)
        # Moves: promotions, transfers between stores, department changes, contractor conversions.
        moves = [("promotion", "sales-associate", "key-holder")] * 12 + [("promotion", "key-holder", "assistant-manager")] * 4
        moves += [("transfer", "sales-associate", "sales-associate")] * 10 + [("department", "it-support", "buyer")] * 2
        moves += [("department", "finance-analyst", "payroll-admin")] * 2 + [("conversion", "seasonal-associate", "sales-associate")] * 7
        for kind, frm, to in moves:
            d = self.workday()
            eff = d.replace(hour=8).timestamp()
            w = self.pick(lambda w, s, frm=frm: s["job"] == frm, eff)
            location = self.staff[w]["location"]
            if kind == "transfer":
                location = rng.choice([s for s in c.stores if s != location])
            elif c.jobs[to].at == "hq":
                location = "hq"
            self.event(
                w,
                "move",
                eff,
                eff - rng.randint(1, 10) * DAY,
                job=to,
                location=location,
                manager=self.manager_for(to, location, exclude=w),
                change=kind,
                contractor=c.jobs[to].contractor,
            )
            self.staff[w].update(job=to, location=location)
            self.case(kind, w)
        # Name changes; leaves of absence and returns.
        for _ in range(6):
            d = self.workday()
            w = self.pick(lambda w, s: True, d.timestamp())
            _, given, old = self.identity[w][-1]
            surname = rng.choice([s for s in SURNAMES if s != old])
            eff = d.replace(hour=0).timestamp()
            self.identity[w].append((eff, given, surname))
            self.event(w, "rename", eff, eff - 2 * DAY, preferred=given, surname=surname)
            self.case("rename", w)
        for i in range(7):
            d = self.workday(month=rng.randint(1, 9))
            eff = d.replace(hour=0).timestamp()
            w = self.pick(lambda w, s: s["job"] in ("sales-associate", "buyer", "finance-analyst") and "absent" not in s, eff)
            self.staff[w]["absent"] = True
            self.event(w, "leave-of-absence", eff, eff - 5 * DAY)
            if i < 6:
                back = eff + rng.randint(30, 90) * DAY
                self.event(w, "return-from-leave", back, back - 7 * DAY)
            self.staff[w]["last"] = 1e18  # nothing else for someone on leave this year
            self.case("leave of absence", w)
        # People coming back: two within a month (their old account still exists), two later.
        for gap_days in (14, 21, 90, 150):
            d = self.workday(month=rng.randint(2, 6))
            eff = d.replace(hour=17).timestamp()
            leaver = self.pick(lambda w, s: s["job"] == "sales-associate" and "absent" not in s, eff)
            self.leave(leaver, eff, eff - 10 * DAY, "notice")
            back = datetime.fromtimestamp(eff + gap_days * DAY, TZ).replace(hour=9).timestamp()
            self.hire("sales-associate", back, back - 7 * DAY, worker=leaver, location=self.staff[leaver]["location"])
            self.staff[leaver]["last"] = 1e18  # kept clear of anything else this year
            self.case("returner within a month" if gap_days < 30 else "returner later", leaver)
        # Seasonal contractors: more hired in November, every one leaving at closing time on 31 December.
        for _ in range(23):
            st = self.workday(month=11).replace(hour=9).timestamp()
            self.hire("seasonal-associate", st, st - rng.randint(3, 10) * DAY)
        closing = at(y, 12, 31, 17)
        for w, s in list(self.staff.items()):
            if s["active"] and s["job"] == "seasonal-associate":
                self.leave(w, closing, at(y, 12, 1, 10), "seasonal")
                self.case("seasonal", w)

        events = [e for e in self.events if e.entered < end or e.effective < end]
        return Year(start, end, events, self.identity, self.attempts(end), self.incidents(), self.cases)

    def attempts(self, end: float) -> list[dict[str, Any]]:
        """Twelve leavers try their old account in the days after, some through a saved session (a refresh token)."""
        leavers = [(w, s["left"]) for w, s in self.staff.items() if "left" in s and s["left"] < end - 12 * DAY and w not in self.cases.get("backdated", [])]
        out = []
        for w, left in self.rng.sample(leavers, 12):
            out.append({"worker": w, "at": left + self.rng.randint(1, 10) * DAY + self.rng.randint(8, 20) * 3600, "refresh_token": self.rng.random() < 0.4})
        # The backdated leavers keep working until HR catches up: they sign in after they've gone.
        for w in self.cases.get("backdated", []):
            left = self.staff[w]["left"]
            out.append({"worker": w, "at": left + 0.9 * DAY, "refresh_token": False, "backdated": True})
        return out

    def incidents(self) -> list[dict[str, Any]]:
        """Two admins changing access by hand, outside the workflows."""
        y = self.year
        # A July leaver whose account still exists on 11 August (it's deleted 30 days after they go).
        july = sorted((w for w, s in self.staff.items() if "left" in s and at(y, 7, 13) <= s["left"] < at(y, 8, 1)), key=lambda w: -self.staff[w]["left"])
        associate = [w for w, s in self.staff.items() if s["active"] and s["job"] == "sales-associate"]
        return [
            {"at": at(y, 8, 11, 14, 5), "admin": "it-admin@northwind.example.com", "worker": july[0], "enable": True, "add_group": "app-finance-analyst"},
            {"at": at(y, 10, 6, 11, 40), "admin": "it-admin@northwind.example.com", "worker": associate[0], "enable": False, "add_group": "app-payroll-admin"},
        ]


def generate(company: Company, seed: int = 2027, year: int = 2027) -> Year:
    return Generator(company, seed, year).build()


def describe(y: Year) -> dict[str, int]:
    """The tricky cases, counted: the README's table comes from this."""
    return {k: len(v) for k, v in y.cases.items() if k != "starting staff"}


def year_days(y: Year) -> list[datetime]:
    d = datetime.fromtimestamp(y.start, TZ)
    out = []
    while d.timestamp() < y.end:
        out.append(d)
        d += timedelta(days=1)
    return out
