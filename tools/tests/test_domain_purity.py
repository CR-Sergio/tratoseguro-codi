from pathlib import Path

from domain_purity import check_connector_source, check_source, main


def errs(src: str) -> list[str]:
    return check_source("backend/trato/domain/x.py", src)


def test_real_domain_is_clean() -> None:
    assert main(Path("backend/trato/domain")) == 0


def test_clock_and_io_imports_are_rejected_with_the_fix() -> None:
    for src in ["import time", "from datetime import datetime", "import boto3", "from trato.adapters import store"]:
        [e] = errs(src)
        assert "pass the value in" in e


def test_pure_imports_pass() -> None:
    assert errs("from dataclasses import dataclass\nfrom trato.domain.money import Mxn\nimport hashlib") == []


def test_banned_calls() -> None:
    assert "Return an effect" in errs("print('x')")[0]


def test_wildcard_case_must_be_assert_never() -> None:
    swallow = "match x:\n    case 1:\n        pass\n    case _:\n        return None\n"
    exhaustive = "match x:\n    case 1:\n        pass\n    case _:\n        assert_never(x)\n"
    assert "swallows variants" in errs(swallow)[0]
    assert errs(exhaustive) == []


def test_file_budget() -> None:
    assert "Split by state" in errs("x = 1\n" * 401)[0]


def test_connector_may_not_import_the_escrow_core() -> None:
    assert (
        "assigned to pey" in check_connector_source("backend/peyconnect/x.py", "from trato.adapters import webhooks")[0]
    )
    assert check_connector_source("backend/peyconnect/x.py", "import json\nfrom peyconnect import pey") == []
