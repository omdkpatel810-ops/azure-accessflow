"""The HR system's API, and the workflows' client for it.

In Azure the HR system is its own function app. It replays its year onto the clock at a set speed (a year a day
by default), so the workflows see a live system: who works here, each worker's record, what HR entered in a
window, and who's due for a change. App Service authentication lets only the workflows' identity in.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from accessflow.hr.records import HR, Record, from_view, view


class Replay:
    """The year on a faster clock: `speed` simulated seconds per real second, from `began` (real) at `start`."""

    def __init__(self, start: float, began: float, speed: float) -> None:
        self.start, self.began, self.speed = start, began, speed

    def now(self, real: float) -> float:
        return self.start + (real - self.began) * self.speed


def app(hr: HR, clock: Callable[[], float]) -> Starlette:
    async def workers(request: Request) -> JSONResponse:
        return JSONResponse({"now": clock(), "workers": hr.workers(clock())})

    async def record(request: Request) -> JSONResponse:
        now = clock()
        r = hr.record(request.path_params["worker"], now)
        return JSONResponse(view(r, now)) if r else JSONResponse({"error": "no such worker"}, status_code=404)

    async def entered(request: Request) -> JSONResponse:
        since, until = float(request.query_params["since"]), min(float(request.query_params["until"]), clock())
        return JSONResponse({"workers": sorted({e.worker for e in hr.entered(since, until)})})

    async def due(request: Request) -> JSONResponse:
        since, until = float(request.query_params["since"]), min(float(request.query_params["until"]), clock())
        return JSONResponse({"workers": hr.due(since, until)})

    return Starlette(
        routes=[
            Route("/api/workers", workers),
            Route("/api/workers/{worker}", record),
            Route("/api/entered", entered),
            Route("/api/due", due),
        ]
    )


class HRClient:
    """The workflows' side: the HR API over HTTP, signed in as the workflows (in Azure, with an Entra token)."""

    def __init__(self, client: httpx.Client) -> None:
        self.http = client

    def _get(self, path: str, **params: Any) -> Any:
        r = self.http.get(path, params=params)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        return r.json()

    def record(self, worker: str) -> Record | None:
        v = self._get(f"/api/workers/{worker}")
        return from_view(v) if v else None

    def entered(self, since: float, until: float) -> list[str]:
        return self._get("/api/entered", since=since, until=until)["workers"]

    def due(self, since: float, until: float) -> list[str]:
        return self._get("/api/due", since=since, until=until)["workers"]

    def workers(self) -> list[str]:
        return self._get("/api/workers")["workers"]
