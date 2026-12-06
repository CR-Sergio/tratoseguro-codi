"""B-4 defect 2: a signed-in seller who opens their own invite must not become the buyer, and the
invite must stay unspent so the real buyer can still use it."""

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, full_deal, sign_up


def test_signed_in_seller_cannot_join_their_own_deal_as_buyer(env: Env) -> None:
    session = sign_up(env, Authenticator(), "Vendedor")["session"]
    made = full_deal(env, session)
    deal_id = made["dealId"]
    own = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]}, session=session)
    assert own["http"] == 403 and own["error"] == "OWN_DEAL" and "buyerToken" not in own
    real = call(env, "POST", f"/deals/{deal_id}/join", {"invite": made["invite"]})
    assert real["http"] == 201 and real["buyerToken"]
