"""Onboarding without a password.

1. When the account is made, the hire gets a signed link at their personal address; it expires a week after
   their start date.
2. On day one, the page asks the hire's wallet for an identity check (a credential from an identity
   verification service that has checked their documents).
3. Verified ID calls back with the claims. If the name matches HR's record, the hire is verified; if not, HR
   is told, because a typo is the usual reason.
4. The page receives a Temporary Access Pass when it next polls: one use, an hour, shown once, never stored or
   logged. Asking only on a poll means reloading the page can't use the pass up before the hire sees it.
5. The hire is offered an employee credential, which the leaver workflow revokes when they go.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import unicodedata
from collections.abc import Callable
from typing import Any

from accessflow.engine.graph import Graph
from accessflow.engine.stores import Audit, Mailbox, State
from accessflow.engine.verifiedid import VerifiedID
from accessflow.hr.records import Record


def _plain(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold().replace(" ", "")


class Onboarding:
    def __init__(
        self,
        key: bytes,
        base_url: str,
        vid: VerifiedID,
        graph: Graph,
        state: State,
        audit: Audit,
        mailbox: Mailbox,
        hr_record: Callable[[str], Record | None],
        clock: Callable[[], float],
        hr_inbox: str = "hr@northwind.example.com",
    ) -> None:
        self.key, self.base_url, self.vid, self.graph, self.state, self.audit, self.mail = key, base_url, vid, graph, state, audit, mailbox
        self.hr_record, self.clock, self.hr_inbox = hr_record, clock, hr_inbox

    # --- the link ---------------------------------------------------------------------------------------------

    def _sign(self, payload: str) -> str:
        return base64.urlsafe_b64encode(hmac.new(self.key, payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")

    def link(self, worker: str, expires: float) -> str:
        payload = f"{worker}.{int(expires)}"
        return f"{self.base_url}/onboard?token={payload}.{self._sign(payload)}"

    def worker_for(self, token: str) -> str | None:
        """The worker a link is for, if it's genuine and not expired."""
        try:
            worker, expires, signature = token.rsplit(".", 2)
        except ValueError:
            return None
        if not hmac.compare_digest(signature, self._sign(f"{worker}.{expires}")) or self.clock() > int(expires):
            return None
        return worker

    # --- day one ------------------------------------------------------------------------------------------------

    def start(self, token: str) -> dict[str, Any] | None:
        worker = self.worker_for(token)
        if worker is None:
            return None
        return self.vid.identity_check(f"check:{worker}")

    def callback(self, body: dict[str, Any], api_key: str, expected_key: str) -> bool:
        """Verified ID's callback: an identity check presented, or the employee credential issued."""
        if not hmac.compare_digest(api_key, expected_key):
            return False
        kind, _, worker = str(body.get("state", "")).partition(":")
        st = self.state.get(f"onboarding:{worker}")
        if kind == "check" and body.get("requestStatus") == "presentation_verified":
            claims = body["verifiedCredentialsData"][0]["claims"]
            record = self.hr_record(worker)
            if record is None:
                return False
            _preferred, surname = record.name_at(self.clock())
            if _plain(claims.get("lastName", "")) == _plain(surname):
                st["verified"] = self.clock()
                self.audit.write({"TimeGenerated": self.clock(), "WorkerId": worker, "Action": "identity-verified", "Reason": "verified id"})
            else:
                st["mismatch"] = self.clock()
                self.mail.send(
                    self.hr_inbox, f"Check {worker}'s name", f"{worker}'s identity check says {claims.get('lastName')!r}; HR has {surname!r}. Please correct the record."
                )
                self.audit.write({"TimeGenerated": self.clock(), "WorkerId": worker, "Action": "identity-mismatch", "Reason": "verified id"})
        elif kind == "credential" and body.get("requestStatus") == "issuance_successful":
            self.state.put(f"worker:{worker}", {**self.state.get(f"worker:{worker}"), "credential": True})
            self.audit.write({"TimeGenerated": self.clock(), "WorkerId": worker, "Action": "credential-issued", "Reason": "verified id"})
        else:
            return False
        self.state.put(f"onboarding:{worker}", st)
        return True

    def poll(self, token: str) -> dict[str, Any] | None:
        """What the page shows: waiting, a mismatch for HR, or (once) the pass."""
        worker = self.worker_for(token)
        if worker is None:
            return None
        st = self.state.get(f"onboarding:{worker}")
        if st.get("mismatch"):
            return {"status": "mismatch"}
        if not st.get("verified"):
            return {"status": "waiting"}
        if st.get("pass_given"):
            return {"status": "done"}
        account = self.graph.account(worker)
        if account is None or not account.enabled:
            return {"status": "waiting"}  # day one hasn't started yet
        secret = self.graph.new_pass(account.id)
        st["pass_given"] = self.clock()
        self.state.put(f"onboarding:{worker}", st)
        self.audit.write({"TimeGenerated": self.clock(), "WorkerId": worker, "Action": "pass-issued", "Reason": "verified id"})  # the pass itself is never logged
        return {"status": "pass", "pass": secret, "upn": account.upn}

    def offer_credential(self, token: str) -> dict[str, Any] | None:
        worker = self.worker_for(token)
        record = self.hr_record(worker) if worker else None
        if worker is None or record is None:
            return None
        preferred, surname = record.name_at(self.clock())
        job, location, _ = record.job_at(self.clock())
        return self.vid.offer_employee_credential(f"credential:{worker}", {"employeeId": worker, "givenName": preferred, "surname": surname, "job": job, "location": location})
