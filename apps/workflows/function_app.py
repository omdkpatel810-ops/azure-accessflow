"""The workflows' function app: every trigger runs reconcile, and the onboarding page for new hires."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import azure.functions as func

sys.path.insert(0, str(Path(__file__).parent))  # the deploy copies the accessflow package beside this file

from accessflow import azure_env
from accessflow.onboarding_page import PAGE

app = func.FunctionApp()
_built: dict = {}


def built() -> dict:
    if not _built:
        _built.update(azure_env.workflows())
    return _built


@app.queue_trigger(arg_name="msg", queue_name="hr-events", connection="AccessFlowStorage")
def hr_notice(msg: func.QueueMessage) -> None:
    """HR's notice of an event it just entered."""
    body = json.loads(msg.get_body())
    built()["workflows"].reconcile(body["worker"], f"hr:{body['event']}")


@app.queue_trigger(arg_name="msg", queue_name="timers", connection="AccessFlowStorage")
def timer(msg: func.QueueMessage) -> None:
    """A timer the workflows set, now due."""
    built()["workflows"].reconcile(json.loads(msg.get_body())["worker"], "timer")


@app.timer_trigger(arg_name="t", schedule="30 */5 * * * *")
def sweep(t: func.TimerRequest) -> None:
    built()["workflows"].sweep()


@app.timer_trigger(arg_name="t", schedule="0 0 8 * * *")  # 08:00 UTC: 02:00 in Winnipeg in winter, 03:00 in summer
def nightly(t: func.TimerRequest) -> None:
    built()["workflows"].nightly()


@app.route(route="onboard", methods=["GET"], auth_level=func.AuthLevel.ANONYMOUS)
def onboard_page(req: func.HttpRequest) -> func.HttpResponse:
    if built()["onboarding"].worker_for(req.params.get("token", "")) is None:
        return func.HttpResponse("This link isn't valid, or has expired. Ask HR for a new one.", status_code=403)
    return func.HttpResponse(PAGE, mimetype="text/html")


@app.route(route="onboard/{step}", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def onboard_step(req: func.HttpRequest) -> func.HttpResponse:
    o, token = built()["onboarding"], req.params.get("token", "")
    out = {"start": o.start, "poll": o.poll, "credential": o.offer_credential}[req.route_params["step"]](token)
    if out is None:
        return func.HttpResponse(status_code=403)
    return func.HttpResponse(json.dumps(out), mimetype="application/json", headers={"Cache-Control": "no-store"})


@app.route(route="verifiedid", methods=["POST"], auth_level=func.AuthLevel.ANONYMOUS)
def verified_id_callback(req: func.HttpRequest) -> func.HttpResponse:
    b = built()
    ok = b["onboarding"].callback(req.get_json(), req.headers.get("api-key", ""), b["callback_key"])
    return func.HttpResponse(status_code=200 if ok else 401)
