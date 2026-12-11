from __future__ import annotations

import copy
from typing import Any

import httpx
import pytest
import yaml

from accessflow.company import ROOT, Company, load
from accessflow.engine.graph import Graph
from accessflow.fakes import Clock, FakeGraph


@pytest.fixture
def company() -> Company:
    return load()


@pytest.fixture
def raw() -> dict[str, Any]:
    return copy.deepcopy(yaml.safe_load((ROOT / "company.yaml").read_text()))


@pytest.fixture
def clock() -> Clock:
    return Clock(1_800_000_000.0)


@pytest.fixture
def fake(company, clock) -> FakeGraph:
    return FakeGraph(clock, company.all_groups(), throttle=0.0)


@pytest.fixture
def graph(fake, clock, company) -> Graph:
    return Graph(httpx.Client(transport=fake.transport()), fake.admin_unit, company.upn_domain, sleep=clock.sleep)
