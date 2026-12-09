"""The ops report is the one place the seller's whole CLABE is shown, and only when a payout to him is waiting."""

from conftest import Env
from test_accounts_api import call as api_call
from test_accounts_api import full_deal, fund
from test_email_accounts import verified_account
from test_ops import run
from test_profile_api import CLABE, put_payout, pw

from trato.domain.model import Settling


def settling_deal(env: Env, session: str) -> str:
    made = full_deal(env, session)
    buyer = fund(env, made)
    deal_id = made["dealId"]
    pass_token = api_call(env, "POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    done = api_call(env, "POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, made["sellerToken"])
    assert done["state"] == "Settling"
    return str(deal_id)


def test_a_waiting_release_shows_the_sellers_clabe(env: Env) -> None:
    session = verified_account(env)
    assert put_payout(session, proof=pw())["http"] == 200
    deal_id = settling_deal(env, session)
    loaded = env.store.load(deal_id)
    assert loaded is not None and isinstance(loaded[0].state, Settling)
    text = "\n".join(run(env, deal_id))
    assert f"seller payout: send SPEI to CLABE {CLABE} (BBVA México)" in text


def test_a_waiting_release_without_a_clabe_says_it_is_missing(env: Env) -> None:
    session = verified_account(env)
    text = "\n".join(run(env, settling_deal(env, session)))
    assert "no CLABE on file" in text and CLABE not in text


def test_a_waiting_release_of_a_seller_without_an_account_says_it_is_missing(env: Env) -> None:
    made = full_deal(env)
    buyer = fund(env, made)
    deal_id = made["dealId"]
    pass_token = api_call(env, "POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    api_call(env, "POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, made["sellerToken"])
    assert "no CLABE on file" in "\n".join(run(env, deal_id))


def test_no_waiting_release_shows_no_payout_line(env: Env) -> None:
    session = verified_account(env)
    put_payout(session, proof=pw())
    made = full_deal(env, session)
    text = "\n".join(run(env, made["dealId"]))
    assert "seller payout" not in text and CLABE not in text
