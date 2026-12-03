"""Account routes: `/auth/*` and `/me*` (design: docs/design/accounts.md). Called from `api.handler`, which
parses the body as JSON first. Browser credentials are parsed into bytes here, at the boundary; the
cryptography lives in `trato.adapters.webauthn`. Every failed ceremony burns its one-time challenge."""

from __future__ import annotations

import json
import re
import secrets
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from trato.adapters.accounts import Account, AccountConflict, ChallengeKind, Credential
from trato.adapters.webauthn import (
    ALGS,
    StoredKey,
    WebAuthnError,
    b64url_decode,
    b64url_encode,
    verify_assertion,
    verify_registration,
)
from trato.domain.edges import can_hold_money, public_status
from trato.domain.ledger import balances, hold
from trato.domain.model import Closed, Expired
from trato.domain.money import ZERO, Mxn, to_decimal_string
from trato.handlers import wiring

Body = dict[str, Any]
Response = dict[str, Any]


def resp(status: int, body: Body) -> Response:
    return {"statusCode": status, "headers": {"content-type": "application/json"}, "body": json.dumps(body)}


def header(headers: dict[str, str], name: str) -> str:
    for k, v in headers.items():
        if k.lower() == name:
            return v
    return ""


def session_account(headers: dict[str, str]) -> str | None:
    deps = wiring.get()
    return deps.accounts.session_account(header(headers, "x-trato-session"), deps.now_ms() // 1000)


def _account_json(a: Account) -> Body:
    creds = [{"id": c.id, "alg": c.alg, "signCount": c.sign_count} for c in a.credentials]
    return {"id": a.id, "displayName": a.display_name, "createdAt": a.created_at, "credentials": creds}


def _display_name(body: Body) -> str | None:
    name = body.get("displayName")
    if not isinstance(name, str):
        return None
    name = " ".join(name.split())
    return name if 1 <= len(name) <= 40 else None


@dataclass(frozen=True, slots=True)
class Browser:
    """A PublicKeyCredential as the browser serialises it, decoded."""

    id: str
    client_data: bytes
    attestation_object: bytes
    authenticator_data: bytes
    signature: bytes
    user_handle: bytes | None


def _parse_credential(raw: object) -> Browser:
    if not isinstance(raw, dict) or raw.get("type") != "public-key" or not isinstance(raw.get("response"), dict):
        raise WebAuthnError("credential is malformed")
    r: Body = raw["response"]
    cred_id = raw.get("id")
    if not isinstance(cred_id, str) or b64url_encode(b64url_decode(cred_id)) != cred_id:
        raise WebAuthnError("credential id is not base64url")
    if "rawId" in raw and raw["rawId"] != cred_id:
        raise WebAuthnError("rawId does not match id")

    def part(key: str, needed: bool) -> bytes:
        return b64url_decode(r.get(key)) if needed or r.get(key) else b""

    handle = r.get("userHandle")
    return Browser(
        cred_id,
        part("clientDataJSON", True),
        part("attestationObject", "attestationObject" in r),
        part("authenticatorData", "authenticatorData" in r),
        part("signature", "signature" in r),
        b64url_decode(handle) if isinstance(handle, str) and handle else None,
    )


def _rp() -> tuple[str, str] | None:
    origin = wiring.get().web_origin
    parts = urlparse(origin)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return origin, parts.hostname


_NO_ORIGIN = resp(500, {"error": "WEB_ORIGIN is not configured", "detail": "set it to the site's https URL"})
_BAD_CHALLENGE = resp(400, {"error": "CHALLENGE_INVALID", "detail": "expired or already used; start again"})


def _issue(kind: ChallengeKind, account_id: str, name: str) -> tuple[str, str]:
    deps = wiring.get()
    challenge, challenge_id = b64url_encode(secrets.token_bytes(32)), secrets.token_urlsafe(16)
    deps.accounts.put_challenge(challenge_id, kind, challenge, account_id, name, deps.now_ms() // 1000)
    return challenge_id, challenge


def _creation_options(kind: ChallengeKind, account_id: str, name: str, exclude: list[Credential]) -> Response:
    rp = _rp()
    if rp is None:
        return _NO_ORIGIN
    challenge_id, challenge = _issue(kind, account_id, name)
    public_key = {
        "rp": {"id": rp[1], "name": "TratoSeguro"},
        "user": {"id": b64url_encode(account_id.encode()), "name": name, "displayName": name},
        "challenge": challenge,
        "pubKeyCredParams": [{"type": "public-key", "alg": alg} for alg in ALGS],
        "authenticatorSelection": {
            "residentKey": "required",
            "requireResidentKey": True,
            "userVerification": "required",
        },
        "excludeCredentials": [{"type": "public-key", "id": c.id} for c in exclude],
        "attestation": "none",
        "timeout": 120_000,
    }
    return resp(200, {"challengeId": challenge_id, "publicKey": public_key})


def _register_options(body: Body) -> Response:
    name = _display_name(body)
    if name is None:
        return resp(400, {"error": "displayName must be 1 to 40 characters"})
    return _creation_options("register", secrets.token_urlsafe(16), name, [])


def _new_credential(
    body: Body, kind: ChallengeKind, expected_account: str | None
) -> tuple[str, str, Credential] | Response:
    """Verify a registration. Returns (accountId, displayName, credential) or an error response."""
    deps, rp = wiring.get(), _rp()
    if rp is None:
        return _NO_ORIGIN
    try:
        cred = _parse_credential(body.get("credential"))
        ch = deps.accounts.take_challenge(str(body.get("challengeId", "")), kind, deps.now_ms() // 1000)
        if ch is None or (expected_account is not None and ch.account_id != expected_account):
            return _BAD_CHALLENGE
        new = verify_registration(cred.client_data, cred.attestation_object, b64url_decode(ch.challenge), *rp)
        if b64url_encode(new.credential_id) != cred.id:
            raise WebAuthnError("credential id does not match the attestation")
    except WebAuthnError as e:
        return resp(400, {"error": "PASSKEY_REJECTED", "detail": e.reason})
    return ch.account_id, ch.display_name, Credential(cred.id, new.alg, b64url_encode(new.cose_key), new.sign_count)


def _start_session(account: Account) -> Response:
    deps = wiring.get()
    token = deps.new_token()
    deps.accounts.put_session(token, account.id, deps.now_ms() // 1000)
    return resp(200, {"session": token, "account": _account_json(account)})


def _register_verify(body: Body) -> Response:
    deps = wiring.get()
    made = _new_credential(body, "register", None)
    if isinstance(made, dict):
        return made
    account_id, name, cred = made
    try:
        deps.accounts.create(account_id, name, cred, deps.now_ms())
    except AccountConflict:
        return resp(
            409, {"error": "CREDENTIAL_EXISTS", "detail": "this passkey already belongs to an account; sign in"}
        )
    account = deps.accounts.get(account_id)
    assert account is not None
    return _start_session(account)


def _login_options() -> Response:
    rp = _rp()
    if rp is None:
        return _NO_ORIGIN
    challenge_id, challenge = _issue("login", "", "")
    public_key = {"challenge": challenge, "rpId": rp[1], "userVerification": "required", "timeout": 120_000}
    return resp(200, {"challengeId": challenge_id, "publicKey": public_key})


def _login_verify(body: Body) -> Response:
    deps, rp = wiring.get(), _rp()
    if rp is None:
        return _NO_ORIGIN
    refused = resp(401, {"error": "PASSKEY_REJECTED", "detail": "this passkey could not sign you in"})
    try:
        cred = _parse_credential(body.get("credential"))
        ch = deps.accounts.take_challenge(str(body.get("challengeId", "")), "login", deps.now_ms() // 1000)
        if ch is None:
            return _BAD_CHALLENGE
        account_id = deps.accounts.account_for_credential(cred.id)
        account = None if account_id is None else deps.accounts.get(account_id)
        stored = None if account is None else next((c for c in account.credentials if c.id == cred.id), None)
        if account is None or stored is None:
            return refused
        if cred.user_handle is not None and cred.user_handle != account.id.encode():
            return refused
        count = verify_assertion(
            cred.client_data,
            cred.authenticator_data,
            cred.signature,
            b64url_decode(ch.challenge),
            rp[0],
            rp[1],
            StoredKey(stored.alg, b64url_decode(stored.public_key), stored.sign_count),
        )
    except WebAuthnError as e:
        return resp(401, {"error": "PASSKEY_REJECTED", "detail": e.reason})
    if not deps.accounts.bump_sign_count(account, stored, count):
        return refused
    return _start_session(deps.accounts.get(account.id) or account)


def _logout(headers: dict[str, str]) -> Response:
    token = header(headers, "x-trato-session")
    if token:
        wiring.get().accounts.end_session(token)
    return resp(200, {})


def _my_deals(account_id: str, hidden: bool = False) -> list[Body]:
    """The account's deals. Hidden ones are left out, or are the only ones with `hidden`. A hidden deal whose
    version moved since it was hidden counts as visible again."""
    deps = wiring.get()
    out: list[Body] = []
    for link in deps.accounts.linked_deals(account_id):
        loaded = deps.store.load(link.deal_id)
        if loaded is None:
            continue
        deal = loaded[0]
        if (link.hidden_at is not None and deal.version <= (link.hidden_version or 0)) != hidden:
            continue
        txs = deps.store.ledger(link.deal_id)
        moves = [
            {"reason": tx.reason, "amount": to_decimal_string(Mxn(sum(max(e.amount.centavos, 0) for e in tx.entries)))}
            for tx in txs
        ]
        held = -balances(txs).get(hold(link.deal_id), ZERO)
        out.append(
            {
                "dealId": link.deal_id,
                "role": link.role,
                "title": link.title,
                "amount": link.amount,
                "state": type(deal.state).__name__,
                "status": public_status(deal.state),
                "linkedAt": link.linked_at,
                "movements": moves,
                "held": max(held.centavos, 0),
            }
        )
    return out


_DEAL_PATH = re.compile(r"^/me/deals/([0-9a-f]{32})/(hide|unhide)$")


def _hide(account_id: str, deal_id: str, hide: bool) -> Response:
    """Hide or unhide one deal for this account only. The deal, its ledger and the other party are untouched.
    If money arrives right after the check, the version moves and the deal shows again by itself."""
    deps = wiring.get()
    loaded = deps.store.load(deal_id)
    if loaded is None or not any(link.deal_id == deal_id for link in deps.accounts.linked_deals(account_id)):
        return resp(404, {"error": "DEAL_NOT_FOUND", "detail": "this deal is not in your account"})
    deal = loaded[0]
    if hide and can_hold_money(deal.state):
        return resp(409, {"error": "MONEY_HELD", "detail": "No puedes ocultar un trato mientras hay dinero en juego"})
    if hide:
        deps.accounts.hide(account_id, deal_id, deal.version, deps.now_ms())
    else:
        deps.accounts.unhide(account_id, deal_id)
    return resp(200, {"dealId": deal_id, "hidden": hide})


def resurface(deal_id: str) -> None:
    """A change that does not move the deal's version (the buyer joining) still shows it again to every account."""
    deps = wiring.get()
    for account_id in deps.store.load_accounts(deal_id):
        deps.accounts.unhide(account_id, deal_id)


def _me(account: Account) -> Response:
    deals = _my_deals(account.id)
    done = [d for d in deals if d["state"] in (Closed.__name__, Expired.__name__)]
    held = sum(int(d["held"]) for d in deals if d not in done)
    stats = {"active": len(deals) - len(done), "closed": len(done), "protectedAmount": to_decimal_string(Mxn(held))}
    return resp(200, {"account": _account_json(account), "stats": stats})


def handle(
    method: str, path: str, body: Body, headers: dict[str, str], query: dict[str, str] | None = None
) -> Response | None:
    """None when the path is not an account route."""
    deps = wiring.get()
    if method == "POST" and path == "/auth/register/options":
        return _register_options(body)
    if method == "POST" and path == "/auth/register/verify":
        return _register_verify(body)
    if method == "POST" and path == "/auth/login/options":
        return _login_options()
    if method == "POST" and path == "/auth/login/verify":
        return _login_verify(body)
    if method == "POST" and path == "/auth/logout":
        return _logout(headers)
    if not (path == "/me" or path.startswith("/me/")):
        return None
    account_id = session_account(headers)
    account = None if account_id is None else deps.accounts.get(account_id)
    if account is None:
        return resp(401, {"error": "SESSION_INVALID", "detail": "send X-Trato-Session; sign in again"})
    if method == "GET" and path == "/me":
        return _me(account)
    if method == "POST" and path == "/me":
        name = _display_name(body)
        if name is None:
            return resp(400, {"error": "displayName must be 1 to 40 characters"})
        deps.accounts.rename(account.id, name)
        return resp(200, {"account": _account_json(deps.accounts.get(account.id) or account)})
    if method == "GET" and path == "/me/deals":
        shown = _my_deals(account.id, hidden=(query or {}).get("hidden") == "1")
        return resp(200, {"deals": [{k: v for k, v in d.items() if k != "held"} for d in shown]})
    hiding = _DEAL_PATH.match(path)
    if method == "POST" and hiding:
        return _hide(account.id, hiding.group(1), hiding.group(2) == "hide")
    if method == "POST" and path == "/me/devices/options":
        return _creation_options("device", account.id, account.display_name, list(account.credentials))
    if method == "POST" and path == "/me/devices/verify":
        made = _new_credential(body, "device", account.id)
        if isinstance(made, dict):
            return made
        try:
            deps.accounts.add_credential(account.id, made[2])
        except AccountConflict:
            return resp(409, {"error": "CREDENTIAL_EXISTS", "detail": "this passkey is already registered"})
        return resp(200, {"account": _account_json(deps.accounts.get(account.id) or account)})
    return resp(404, {"error": "no such route"})
