import pytest

from trato.domain import ledger
from trato.domain.ledger import Entry, LedgerTx, UnbalancedLedger
from trato.domain.money import ZERO, Mxn


def test_post_balances_by_construction() -> None:
    tx = ledger.post("FUNDING", ledger.CLEARING, [(ledger.hold("d"), Mxn(150)), ("revenue:fee", Mxn(7))])
    assert ledger.tx_sum(tx) == ZERO
    assert tx.entries[0] == Entry(ledger.CLEARING, Mxn(157))


def test_an_unbalanced_transaction_cannot_be_built() -> None:
    with pytest.raises(UnbalancedLedger, match="sums to 1 centavos"):
        LedgerTx("FUNDING", (Entry(ledger.CLEARING, Mxn(101)), Entry(ledger.hold("d"), Mxn(-100))))
