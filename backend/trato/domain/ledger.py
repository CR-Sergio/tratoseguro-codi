"""Double-entry ledger. Debits are positive, credits negative; every transaction sums to zero.

`post` builds a balanced transaction by construction: the one debit equals the sum of the credits.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from trato.domain.money import ZERO, Mxn

CLEARING = "asset:pey_clearing"  # money that reached the team's own CLABE (model C)
FEE_REVENUE = "revenue:fee"


def hold(deal_id: str) -> str:
    return f"liability:hold:{deal_id}"


def late_funds(deal_id: str) -> str:
    return f"liability:late_funds:{deal_id}"


def payable(deal_id: str, party: str) -> str:
    return f"liability:payable:{party.lower()}:{deal_id}"


@dataclass(frozen=True, slots=True)
class Entry:
    account: str
    amount: Mxn


@dataclass(frozen=True, slots=True)
class LedgerTx:
    reason: str
    entries: tuple[Entry, ...]


def post(reason: str, debit: str, credits: Iterable[tuple[str, Mxn]]) -> LedgerTx:
    legs = tuple(Entry(account, -amount) for account, amount in credits if amount != ZERO)
    total = sum((-e.amount.centavos for e in legs), 0)
    return LedgerTx(reason, (Entry(debit, Mxn(total)), *legs))


def tx_sum(tx: LedgerTx) -> Mxn:
    return Mxn(sum(e.amount.centavos for e in tx.entries))


def balances(txs: Iterable[LedgerTx]) -> dict[str, Mxn]:
    out: dict[str, Mxn] = {}
    for tx in txs:
        for e in tx.entries:
            out[e.account] = out.get(e.account, ZERO) + e.amount
    return out
