"""The HR system's function app: its API (only the workflows may call it), and its notices, one per event as HR
enters it, onto the workflows' queue. It replays its simulated year onto the clock."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import azure.functions as func

sys.path.insert(0, str(Path(__file__).parent))

from accessflow.azure_env import Settings
from accessflow.company import load
from accessflow.hr.api import app as hr_api
from accessflow.hr.people import generate
from accessflow.hr.records import HR

settings = Settings(os.environ)
replay = settings.replay()
company = load()
year = generate(company, int(settings.get("SEED", "2027")), int(settings.get("YEAR", "2027")))
records = HR(year.events)
clock = lambda: replay.now(time.time())  # noqa: E731

app = func.AsgiFunctionApp(app=hr_api(records, clock), http_auth_level=func.AuthLevel.ANONYMOUS)  # App Service authentication guards it


@app.timer_trigger(arg_name="t", schedule="0 * * * * *")
@app.queue_output(arg_name="out", queue_name="hr-events", connection="AccessFlowStorage")
def notices(t: func.TimerRequest, out: func.Out[list[str]]) -> None:
    """Every minute: a notice for each event HR entered in the minute just gone (by the replay's clock)."""
    now = clock()
    out.set([json.dumps({"worker": e.worker, "event": e.id, "kind": e.kind}) for e in records.entered(now - 60 * replay.speed, now)])
