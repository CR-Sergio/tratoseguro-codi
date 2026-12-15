"""F-36 round 2: what the adversarial review found. Synthetic CLABEs and phones only."""

from typing import Any

import pytest
from authenticator import Authenticator
from conftest import Env
from test_accounts_api import ORIGIN, RP, full_deal, fund, sign_up
from test_accounts_api import call as api_call
from test_email_accounts import ANA, PW, call, forgot, login, mailer, reset, verified_account
from test_ops import run
from test_profile_api import CLABE, OTHER_CLABE, passkey_proof, profile, put_payout, pw

from trato.adapters.profile import SPEI_BANKS, check_digit, clabe_problem, normalize_legal_name, normalize_phone
from trato.domain.model import Closed, FundedInPerson, Settling
from trato.handlers import accounts_routes, timers, wiring

ARABIC = str.maketrans("0123456789", "٠١٢٣٤٥٦٧٨٩")
NEW_PW = "otra contraseña nueva larga"


def synth(bank: str) -> str:
    first17 = bank + "000" + "12345678901"
    return first17 + str(check_digit(first17))


def stored_clabe(session: str) -> str | None:
    account_id = call("GET", "/me", session=session)["account"]["id"]
    account = wiring.get().accounts.get(account_id)
    return None if account is None else account.payout_clabe


# ---- 1. the operator sees the payout in the state the deal is really in ----


def released(env: Env, session: str, drain: bool) -> str:
    made = full_deal(env, session)
    buyer = fund(env, made)
    deal_id = made["dealId"]
    pass_token = api_call(env, "POST", f"/deals/{deal_id}/handover-pass", {}, buyer)["pass"]
    done = api_call(env, "POST", f"/deals/{deal_id}/handover", {"pass": pass_token}, made["sellerToken"])
    assert done["state"] == "Settling"
    if drain:
        env.drain(deal_id)  # what the stream-triggered outbox Lambda does seconds later
    return str(deal_id)


def test_ops_shows_the_clabe_of_a_closed_deal(env: Env) -> None:
    session = verified_account(env)
    assert put_payout(session, proof=pw())["http"] == 200
    deal_id = released(env, session, drain=True)
    loaded = env.store.load(deal_id)
    assert loaded is not None and isinstance(loaded[0].state, Closed)
    text = "\n".join(run(env, deal_id))
    assert f"liquidación a quien vende: CLABE {CLABE}" in text


def test_ops_says_the_clabe_is_missing_for_a_closed_deal(env: Env) -> None:
    session = verified_account(env)
    deal_id = released(env, session, drain=True)
    text = "\n".join(run(env, deal_id))
    assert "liquidación a quien vende" in text and "no CLABE on file" in text


def test_ops_shows_the_clabe_while_settling_too(env: Env) -> None:
    session = verified_account(env)
    assert put_payout(session, proof=pw())["http"] == 200
    deal_id = released(env, session, drain=False)
    loaded = env.store.load(deal_id)
    assert loaded is not None and isinstance(loaded[0].state, Settling)
    assert f"liquidación a quien vende: CLABE {CLABE}" in "\n".join(run(env, deal_id))


def test_a_refund_to_the_buyer_never_shows_the_sellers_clabe_even_when_closed(env: Env) -> None:
    session = verified_account(env)
    assert put_payout(session, proof=pw())["http"] == 200
    made = full_deal(env, session)
    fund(env, made)
    deal_id = made["dealId"]
    funded = env.store.load(deal_id)
    assert funded is not None and isinstance(funded[0].state, FundedInPerson)
    env.clock[0] = funded[0].state.meetup_deadline + 1
    timers.handler({"timer": "MEETUP", "dealId": deal_id})
    for drained in (False, True):
        if drained:
            env.drain(deal_id)
        loaded = env.store.load(deal_id)
        assert loaded is not None and isinstance(loaded[0].state, Settling | Closed)
        assert loaded[0].state.settlement.to_seller.centavos == 0
        text = "\n".join(run(env, deal_id))
        assert CLABE not in text and "liquidación a quien vende" not in text and "seller payout" not in text


# ---- 2. the bank catalog is Banxico's ----


@pytest.mark.parametrize("bank", ["167", "166", "661", "002", "012", "638", "721", "137"])
def test_real_spei_banks_are_accepted(bank: str) -> None:
    assert clabe_problem(synth(bank)) is None


def test_the_catalog_is_banxicos_list_with_its_date() -> None:
    from trato.adapters import spei_banks

    assert spei_banks.SAVED_ON == "2026-12-08"
    assert len(spei_banks.BANXICO_PARTICIPANTS) == 97
    assert len(SPEI_BANKS) >= 96
    assert all(len(code) == 3 and code.isdigit() for code in SPEI_BANKS)
    assert SPEI_BANKS["167"].upper().startswith("HEY") and SPEI_BANKS["661"].upper() == "KLAR"


def test_an_unlisted_bank_is_still_refused() -> None:
    assert clabe_problem(synth("999")) is not None and clabe_problem(synth("001")) is not None


# ---- 3. names that render blank or hold numbers ----


@pytest.mark.parametrize(
    "name",
    ["ㅤㅤ", "AnaㅤPérez", "AnaﾠPérez", "AnaᅟPérez", "Ana²", "Ana ½", "Ⅳ Pérez", "① Pérez", "〇〇", "Ana 2"],
)
def test_names_with_fillers_or_numbers_are_refused(name: str) -> None:
    assert normalize_legal_name(name) is None


def test_ordinary_names_still_pass() -> None:
    assert normalize_legal_name("María-José O'Brien Núñez") == "María-José O'Brien Núñez"
    assert normalize_legal_name("李 小龍") == "李 小龍"


def test_an_nfd_legal_name_is_stored_composed(env: Env) -> None:
    session = verified_account(env)
    decomposed = "Jose\u0301 Nu\u0301n\u0303ez"
    assert decomposed != "José Núñez"
    assert normalize_legal_name(decomposed) == "José Núñez"
    r = call("PATCH", "/me/profile", {"legalName": decomposed}, session=session)
    assert r["http"] == 200 and r["profile"]["legalName"] == "José Núñez"


# ---- 4. PATCH changes the phone only when it is in the body ----


def test_a_name_only_patch_keeps_the_phone(env: Env) -> None:
    session = verified_account(env)
    assert (
        call("PATCH", "/me/profile", {"legalName": "Ana Pérez", "phone": "8112345678"}, session=session)["http"] == 200
    )
    assert call("PATCH", "/me/profile", {"legalName": "Ana María Pérez"}, session=session)["http"] == 200
    assert profile(session)["phone"] == {"number": "8112345678", "verified": False}


@pytest.mark.parametrize("empty", [None, ""])
def test_phone_null_removes_the_phone(env: Env, empty: Any) -> None:
    session = verified_account(env)
    call("PATCH", "/me/profile", {"legalName": "Ana Pérez", "phone": "8112345678"}, session=session)
    assert call("PATCH", "/me/profile", {"legalName": "Ana Pérez", "phone": empty}, session=session)["http"] == 200
    assert profile(session)["phone"] is None


# ---- 5. common phone formats ----


@pytest.mark.parametrize(
    "raw",
    ["+52 1 81 1234 5678", "521 8112345678", "5218112345678", "044 81 1234 5678", "045 8112345678",
     "0052 81 1234 5678", "+52 81 1234-5678", "(81) 1234 5678", "8112345678"],
)  # fmt: skip
def test_common_phone_formats_normalize_to_ten_digits(raw: str) -> None:
    assert normalize_phone(raw) == "8112345678"


@pytest.mark.parametrize("raw", ["81123456", "811234567890123", "+1 81 1234 5678", "abc", "044 811234567", ""])
def test_wrong_phones_are_still_refused(raw: str) -> None:
    assert normalize_phone(raw) is None


# ---- 6. guards no test caught ----


def test_a_clabe_with_ascii_bank_and_arabic_indic_rest_is_refused(env: Env) -> None:
    session = verified_account(env)
    first17 = "012" + "00012345678901".translate(ARABIC)
    mixed = first17 + str(check_digit(first17))
    assert clabe_problem(mixed) is not None
    assert put_payout(session, mixed, proof=pw())["http"] == 400
    assert stored_clabe(session) is None


def test_a_phone_in_arabic_indic_digits_is_refused(env: Env) -> None:
    session = verified_account(env)
    arabic = "8112345678".translate(ARABIC)
    assert normalize_phone(arabic) is None
    r = call("PATCH", "/me/profile", {"legalName": "Ana Pérez", "phone": arabic}, session=session)
    assert r["http"] == 400 and profile(session)["phone"] is None


def _race(monkeypatch: pytest.MonkeyPatch, between: Any) -> None:
    real = accounts_routes._proof
    fired: list[bool] = []

    def proof_then(account: Any, token: str, body: Any) -> Any:
        out = real(account, token, body)
        if not fired:  # once: the owner's own action goes through _proof too
            fired.append(True)
            between()
        return out

    monkeypatch.setattr(accounts_routes, "_proof", proof_then)


def test_a_payout_racing_a_password_reset_loses(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    stolen = verified_account(env)

    def owner_resets() -> None:
        assert forgot(ANA)["http"] == 202
        assert reset(ANA, mailer().sent[-1].code, NEW_PW)["http"] == 200

    _race(monkeypatch, owner_resets)
    r = put_payout(stolen, OTHER_CLABE, proof=pw())
    monkeypatch.undo()
    assert r["http"] in (401, 409)
    assert stored_clabe(login(ANA, NEW_PW)["session"]) is None


def test_a_payout_racing_an_email_removal_loses(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    phone = Authenticator()
    session = sign_up(env, phone)["session"]
    added = call("POST", "/me/email", {"email": ANA, "password": PW, "proof": passkey_proof(phone)}, session=session)
    assert added["http"] == 202
    done = call(
        "POST", "/auth/email/verify", {"email": ANA, "pendingId": added["pendingId"], "code": mailer().last_code(ANA)}
    )
    assert done["http"] == 200
    stolen = login()["session"]
    account_id = call("GET", "/me", session=done["session"])["account"]["id"]

    def owner_removes_email() -> None:
        r = call("POST", "/me/email/remove", {"proof": passkey_proof(phone)}, session=done["session"])
        assert r["http"] == 200

    _race(monkeypatch, owner_removes_email)
    r = put_payout(stolen, OTHER_CLABE, proof=pw())
    monkeypatch.undo()
    assert r["http"] in (401, 409)
    account = wiring.get().accounts.get(account_id)
    assert account is not None and account.payout_clabe is None


def test_a_payout_racing_a_passkey_removal_loses(env: Env, monkeypatch: pytest.MonkeyPatch) -> None:
    session = verified_account(env)
    phone2 = Authenticator()
    opts = call("POST", "/me/devices/options", {}, session=session)
    cred = phone2.create(opts["publicKey"]["challenge"], ORIGIN, RP)
    added = call(
        "POST", "/me/devices/verify", {"challengeId": opts["challengeId"], "credential": cred, "proof": pw()},
        session=session,
    )  # fmt: skip
    assert added["http"] == 200
    stolen = login()["session"]
    owner = login()["session"]
    account_id = call("GET", "/me", session=owner)["account"]["id"]

    def owner_removes_phone2() -> None:
        assert call("POST", "/me/devices/remove", {"id": phone2.id, "proof": pw()}, session=owner)["http"] == 200

    _race(monkeypatch, owner_removes_phone2)
    r = put_payout(stolen, OTHER_CLABE, proof=passkey_proof(phone2))
    monkeypatch.undo()
    assert r["http"] in (401, 409)
    account = wiring.get().accounts.get(account_id)
    assert account is not None and account.payout_clabe is None
