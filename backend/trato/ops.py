"""Read-only report for the humans: python -m trato.ops <deal id>|--all

Per deal: state, ledger balances, late funds. Then every UNMATCHED# item (a verified payment no deal could take).
Uses the table named by TABLE_NAME and the caller's own AWS credentials. It only reads: no write call exists here.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable
from typing import Any

from boto3.dynamodb.types import TypeDeserializer

from trato.adapters.accounts import AccountStore
from trato.adapters.profile import SPEI_BANKS
from trato.adapters.store import DealStore
from trato.domain import ledger
from trato.domain.ledger import LedgerTx
from trato.domain.model import Closed, Deal, Disputed, PayoutLeg, Settling
from trato.domain.money import ZERO, Mxn, to_decimal_string

PAYLOAD_SHOWN = 200
_de = TypeDeserializer()


def _scan(store: DealStore, sk: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for page in store.db.get_paginator("scan").paginate(
        TableName=store.table,
        FilterExpression="sk = :sk",
        ExpressionAttributeValues={":sk": {"S": sk}},
        ConsistentRead=True,
    ):
        items += [{k: _de.deserialize(v) for k, v in raw.items()} for raw in page["Items"]]
    return items


def deal_ids(store: DealStore) -> list[str]:
    rows = _scan(store, "META")
    return sorted(str(i["pk"]).removeprefix("DEAL#") for i in rows if str(i["pk"]).startswith("DEAL#"))


def deal_lines(store: DealStore, deal: Deal) -> list[str]:
    txs = store.ledger(deal.id)
    balances = ledger.balances(txs)
    lines = [
        f"deal {deal.id}  state={type(deal.state).__name__}  amount={to_decimal_string(deal.terms.amount)}"
        f"  version={deal.version}  title={deal.terms.title!r}"
    ]
    lines += [f"  ledger {account} = {to_decimal_string(v)}" for account, v in sorted(balances.items())]
    if not balances:
        lines.append("  ledger (empty)")
    lines.append(_late_funds_line(txs, ledger.late_funds(deal.id), getattr(deal.state, "refunding", ())))
    lines += _contract_lines(store, deal)
    lines += _dispute_lines(store, deal)
    lines += _payout_lines(store, deal)
    return lines


def _payout_lines(store: DealStore, deal: Deal) -> list[str]:
    """The one place the seller's whole CLABE is shown: to the operator who sends the SPEI. A deal that pays the seller
    is Closed seconds after the release (the payout is confirmed at once), so Settling and Closed both show it. It is
    information: the report cannot know whether someone already sent the SPEI. Missing says so, so the team asks the
    seller for it. A refund to the buyer shows nothing."""
    s = deal.state
    if not (isinstance(s, Settling | Closed) and s.settlement.to_seller.centavos > 0):
        return []
    seller = next((a for a, party in store.load_accounts(deal.id).items() if party == "SELLER"), None)
    account = None if seller is None else AccountStore(store.table, store.db).get(seller)
    if account is None or account.payout_clabe is None:
        return [
            "  liquidación a quien vende: no CLABE on file: ask the seller to add one in Cuenta before sending the SPEI"
        ]
    bank = SPEI_BANKS.get(account.payout_clabe[:3], "unknown bank")
    return [
        f"  liquidación a quien vende: CLABE {account.payout_clabe} ({bank}); "
        "this report cannot tell if the SPEI already went out"
    ]


def _contract_lines(store: DealStore, deal: Deal) -> list[str]:
    """The sealed text's identity and each signature's evidence: the only place the ip, agent and account show."""
    c = deal.terms.contract
    lines = [
        "  contract: LEGACY (the text is not sealed in the hash)"
        if c is None
        else f"  contract: {c.category} v{c.version}"
    ]
    for party, item in sorted(store.signatures(deal.id).items()):
        lines.append(
            f"  signed {party} at {item['at']}: name={item['name']!r} agreed={item['agreed']} "
            f"template={item['template']} v{item['version']} ip={item['ip']!r} "
            f"agent={item['userAgent']!r} account={item['accountId']}"
        )
    return lines


def _dispute_lines(store: DealStore, deal: Deal) -> list[str]:
    s = deal.state
    case = store.case_file(deal.id)
    if not case:
        return []
    lines = [f"  dispute: {len(case)} entries ({sum(1 for e in case if e['by'] == 'SELLER')} seller)"]
    if isinstance(s, Disputed):
        lines.append(f"  dispute open: answer_by={s.answer_by} decide_by={s.decide_by}")
    if isinstance(s, Settling | Closed) and s.settlement.ruling is not None:
        r = s.settlement.ruling
        lines.append(f"  ruling: {r.outcome} by mediator {r.mediator} at {r.at}: {r.note!r}")
    elif isinstance(s, Settling | Closed):
        lines.append(f"  dispute ended: {s.settlement.reason}")
    return lines


def _late_funds_line(txs: list[LedgerTx], account: str, refunding: tuple[PayoutLeg, ...]) -> str:
    """Late funds go back to the buyer by themselves: what arrived, what is returned, what is on its way.
    Funds recorded before the automatic refund have no refund leg in the state: they need a hand."""

    def total(reason: str) -> Mxn:
        return Mxn(
            abs(sum(e.amount.centavos for tx in txs if tx.reason == reason for e in tx.entries if e.account == account))
        )

    arrived, returned = total("LATE_FUNDS"), total("LATE_REFUND")
    if arrived == ZERO:
        return "  late funds: none"
    returning = Mxn(sum(leg.amount.centavos for leg in refunding))
    line = (
        f"  late funds: {to_decimal_string(arrived)} arrived, "
        f"{to_decimal_string(returned)} returned to the buyer, {to_decimal_string(returning)} returning"
    )
    left = arrived.centavos - returned.centavos - returning.centavos
    if left > 0:
        line += f", {to_decimal_string(Mxn(left))} not scheduled: settle by hand"
    return line


def unmatched_lines(store: DealStore) -> list[str]:
    items = sorted(_scan(store, "UNMATCHED"), key=lambda i: str(i["pk"]))
    lines = [f"UNMATCHED payments: {len(items)}"]
    for i in items:
        payload = str(i.get("payload", ""))
        cut = payload[:PAYLOAD_SHOWN] + ("..." if len(payload) > PAYLOAD_SHOWN else "")
        lines.append(f"  {i['pk']}  reason={i.get('reason')}  payload={cut}")
    return lines


def report(store: DealStore, target: str) -> list[str]:
    ids = deal_ids(store) if target == "--all" else [target]
    lines: list[str] = []
    for deal_id in ids:
        try:
            loaded = store.load(deal_id)
            lines += deal_lines(store, loaded[0]) if loaded else [f"deal {deal_id}  not found"]
        except Exception as e:
            lines.append(f"deal {deal_id}  unreadable ({type(e).__name__})")
    if target == "--all" and not ids:
        lines.append("no deals")
    return lines + unmatched_lines(store)


def main(argv: list[str], store: DealStore | None = None, out: Callable[[str], None] = print) -> int:
    if len(argv) != 1 or argv[0] in ("-h", "--help"):
        out("usage: TABLE_NAME=<table> python -m trato.ops <deal id>|--all   (read-only; uses your AWS credentials)")
        return 2
    table = os.environ.get("TABLE_NAME", "")
    if store is None and not table:
        out("TABLE_NAME is not set. Fix: export TABLE_NAME=<the table name of the TratoSeguro stack>")
        return 2
    for line in report(store or DealStore(table), argv[0]):
        out(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
