"""The difference between an account and what it should be, as steps in a safe order.

Removing access always comes first: sign-in off, sessions revoked, passes deleted, groups removed, the
employee credential revoked. Granting comes last: groups, then sign-in on, so nobody ever signs in to half
their access. Every step is safe to repeat, so a run that stops partway is finished by the next.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from accessflow.model import Desired

REMOVING = ("disable", "revoke-sessions", "delete-passes", "remove-group", "revoke-credential")


@dataclass(frozen=True)
class Step:
    action: str
    target: str = ""
    data: dict[str, Any] = field(default_factory=dict)

    @property
    def removes_access(self) -> bool:
        return self.action in REMOVING


@dataclass
class Account:
    """An account as Entra ID has it, and what the workflows remember about it."""

    id: str
    upn: str
    enabled: bool
    groups: frozenset[str]
    attributes: dict[str, str]
    manager: str | None = None  # the manager's worker ID
    has_passes: bool = False
    credential: str | None = None  # the employee credential's index claim, while it's valid


def plan(account: Account | None, want: Desired) -> list[Step]:
    if account is None:
        if not want.exists:
            return []
        manager = [Step("set-manager", data={"manager": want.manager})] if want.manager else []
        return [Step("create", data={"attributes": want.attributes}), *manager, *_grants(None, want)]
    if not want.exists:
        steps = _removals(account, want)
        return [*steps, Step("delete", account.id)]
    steps = _removals(account, want)
    changed = {k: v for k, v in want.attributes.items() if account.attributes.get(k) != v}
    if changed:
        steps.append(Step("update", account.id, {"attributes": changed}))
    if want.manager != account.manager:
        steps.append(Step("set-manager", account.id, {"manager": want.manager}))
    return steps + _grants(account, want)


def _removals(account: Account, want: Desired) -> list[Step]:
    steps = []
    if account.enabled and not want.enabled:
        steps += [Step("disable", account.id), Step("revoke-sessions", account.id)]
    if account.has_passes and not want.enabled:
        steps.append(Step("delete-passes", account.id))
    steps += [Step("remove-group", g) for g in sorted(account.groups - want.groups)]
    if account.credential and not want.enabled:
        steps.append(Step("revoke-credential", account.credential))
    return steps


def _grants(account: Account | None, want: Desired) -> list[Step]:
    have = account.groups if account else frozenset()
    steps = [Step("add-group", g) for g in sorted(want.groups - have)]
    if want.enabled and not (account and account.enabled):
        steps.append(Step("enable"))
    return steps
