"""F-34: GET /me says whether the account finished the first-run tour; POST /me/tour sets it for that account only."""

from authenticator import Authenticator
from conftest import Env
from test_accounts_api import call, sign_up


def test_a_new_account_has_not_finished_the_tour(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    assert call(env, "GET", "/me", session=session)["account"]["tourDone"] is False


def test_the_tour_flag_needs_a_session(env: Env) -> None:
    assert call(env, "POST", "/me/tour", {"done": True})["http"] == 401


def test_the_flag_is_set_once_and_asking_again_keeps_the_first_time(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    first = call(env, "POST", "/me/tour", {"done": True}, session=session)
    assert first["http"] == 200 and first["account"]["tourDone"] is True
    account_id = first["account"]["id"]
    stored = env.store.db.get_item(
        TableName=env.store.table, Key={"pk": {"S": f"ACCOUNT#{account_id}"}, "sk": {"S": "META"}}
    )
    at = stored["Item"]["tourAt"]["N"]
    env.clock[0] += 5000
    again = call(env, "POST", "/me/tour", {"done": True}, session=session)
    assert again["http"] == 200 and again["account"]["tourDone"] is True
    stored = env.store.db.get_item(
        TableName=env.store.table, Key={"pk": {"S": f"ACCOUNT#{account_id}"}, "sk": {"S": "META"}}
    )
    assert stored["Item"]["tourAt"]["N"] == at
    assert call(env, "GET", "/me", session=session)["account"]["tourDone"] is True


def test_it_never_changes_another_account(env: Env) -> None:
    mine = sign_up(env, Authenticator(), "Ana")["session"]
    other = sign_up(env, Authenticator(), "Beto")["session"]
    assert call(env, "POST", "/me/tour", {"done": True}, session=mine)["http"] == 200
    assert call(env, "GET", "/me", session=other)["account"]["tourDone"] is False


def test_only_done_true_is_accepted(env: Env) -> None:
    session = sign_up(env, Authenticator())["session"]
    for body in ({}, {"done": False}, {"done": "yes"}):
        assert call(env, "POST", "/me/tour", body, session=session)["http"] == 400
    assert call(env, "GET", "/me", session=session)["account"]["tourDone"] is False
