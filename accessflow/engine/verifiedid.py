"""Verified ID's request service (presentations and issuance) and admin API (revocation), for onboarding.

The identity check is a credential from an identity verification service; the employee credential is
AccessFlow's own, indexed by the worker's ID so the leaver workflow can find and revoke it.
"""

from __future__ import annotations

import base64
import hashlib
from typing import Any

import httpx

SERVICE = "https://verifiedid.did.msidentity.com/v1.0"


def index_hash(contract_id: str, value: str) -> str:
    """How Verified ID's admin API finds a credential by its indexed claim: SHA-256 of the contract ID and value."""
    return base64.b64encode(hashlib.sha256((contract_id + value).encode()).digest()).decode()


class VerifiedID:
    def __init__(self, client: httpx.Client, authority: str, employee_contract: str, identity_issuers: list[str], callback_url: str, callback_key: str) -> None:
        self.http, self.authority, self.contract = client, authority, employee_contract
        self.issuers, self.callback_url, self.callback_key = identity_issuers, callback_url, callback_key

    def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(f"{SERVICE}{path}", json=body)
        r.raise_for_status()
        return r.json()

    def _callback(self, state: str) -> dict[str, Any]:
        return {"url": self.callback_url, "state": state, "headers": {"api-key": self.callback_key}}

    def identity_check(self, state: str) -> dict[str, Any]:
        """Ask the hire's wallet for an identity check credential from a trusted verification service."""
        return self._post(
            "/verifiableCredentials/createPresentationRequest",
            {
                "authority": self.authority,
                "registration": {"clientName": "Northwind Outfitters onboarding"},
                "callback": self._callback(state),
                "requestedCredentials": [{"type": "IdentityCheck", "purpose": "To confirm who you are before your first sign-in", "acceptedIssuers": self.issuers}],
            },
        )

    def offer_employee_credential(self, state: str, claims: dict[str, str]) -> dict[str, Any]:
        return self._post(
            "/verifiableCredentials/createIssuanceRequest",
            {
                "authority": self.authority,
                "registration": {"clientName": "Northwind Outfitters"},
                "callback": self._callback(state),
                "type": "NorthwindEmployee",
                "manifest": self.contract,
                "claims": claims,
            },
        )

    def revoke(self, employee_id: str) -> int:
        """Revoke every valid employee credential indexed by this worker's ID. Returns how many."""
        base = f"{SERVICE}/verifiableCredentials/authorities/{self.authority}/contracts/{self.contract}/credentials"
        r = self.http.get(base, params={"filter": f"indexclaimhash eq {index_hash(self.contract, employee_id)}"})
        r.raise_for_status()
        n = 0
        for cred in r.json()["value"]:
            if cred["status"] != "revoked":
                self.http.post(f"{base}/{cred['id']}/revoke").raise_for_status()
                n += 1
        return n
