"""What one party may know about the other before signing: how many deals the other party's account closed
without a dispute, and since when the account exists. Nothing else about that account leaves this module."""

from __future__ import annotations

from typing import Any

from trato.adapters.accounts import AccountStore
from trato.adapters.store import DealStore
from trato.domain.edges import public_status
from trato.domain.model import Party

MAX_LINKS = 100


def counterpart(store: DealStore, accounts: AccountStore, deal_id: str, viewer: Party) -> dict[str, Any] | None:
    """The record of the party opposite `viewer`. None while that party has not joined (a seller looking at
    an invite nobody redeemed). `{"account": False}` when they have no linked account. Otherwise
    `released` counts their linked deals whose public status is RELEASED and whose event log has no
    `DisputeOpened`, hidden ones included, reading at
    most the `MAX_LINKS` most recent links to bound the reads; `since` is the account's createdAt in ms."""
    other: Party = "SELLER" if viewer == "BUYER" else "BUYER"
    loaded = store.load(deal_id)
    if loaded is None or (other == "BUYER" and "BUYER" not in loaded[1].values()):
        return None
    account_id = next((a for a, p in store.load_accounts(deal_id).items() if p == other), None)
    account = None if account_id is None else accounts.get(account_id)
    if account_id is None or account is None:
        return {"account": False}
    released = 0
    for link in accounts.linked_deals(account_id)[:MAX_LINKS]:
        found = store.load(link.deal_id)
        if (
            found is not None
            and public_status(found[0].state) == "RELEASED"
            and "DisputeOpened" not in store.events(link.deal_id)
        ):
            released += 1
    return {"account": True, "released": released, "since": account.created_at}
