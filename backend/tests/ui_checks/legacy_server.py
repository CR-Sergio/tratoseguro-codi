"""The dev server where `POST /deals` with category `LEGACY` stores a deal with no contract, as a deal proposed before
contracts looks in the store. It patches the one function that drafts the contract, the way lapse_server patches
the policy. Dev only."""

import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dev_server

from trato.domain.money import Mxn
from trato.handlers import contracts

_parse_new = contracts.parse_new


def parse_new(body: dict[str, Any], amount: Mxn) -> Any:
    if body.get("category") == "LEGACY":
        return contracts.Drafted(str(body["title"]), None)  # type: ignore[arg-type]
    return _parse_new(body, amount)


contracts.parse_new = parse_new
dev_server.main()
