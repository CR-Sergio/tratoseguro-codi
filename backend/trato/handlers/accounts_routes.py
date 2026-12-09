"""Account routes: `/auth/*` and `/me*` (design: docs/design/accounts.md). Called from `api.handler`, which
parses the body as JSON first. Browser credentials are parsed into bytes here, at the boundary; the
cryptography lives in `trato.adapters.webauthn`. Every failed ceremony burns its one-time challenge."""

from __future__ import annotations

import json
import re
import secrets
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal, cast
from urllib.parse import urlparse

from trato.adapters.accounts import Account, AccountConflict, ChallengeKind, Credential, Session, sha256_hex
from trato.adapters.email_accounts import EmailLink, ExistingAccount, NewAccount, NewEmail, Pending, StaleClaim
from trato.adapters.passwords import (
    DUMMY_HASH,
    hash_password,
    mask_email,
    new_code,
    normalize_email,
    password_problem,
    verify_password,
)
from trato.adapters.profile import clabe_problem, mask_clabe, normalize_legal_name, normalize_phone
from trato.adapters.webauthn import (
    ALGS,
    StoredKey,
    WebAuthnError,
    b64url_decode,
    b64url_encode,
    verify_assertion,
    verify_registration,
)
from trato.config import PRIVACY_VERSION, key_fingerprint
from trato.domain.edges import can_hold_money, public_status
from trato.domain.ledger import balances, hold, late_funds, payable
from trato.domain.model import Cancelled, Closed, Expired
from trato.domain.money import ZERO, Mxn, to_decimal_string
from trato.handlers import wiring
from trato.ports import Mail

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
    found = _session(headers)
    return None if found is None else found.account_id


def _session(headers: dict[str, str]) -> Session | None:
    deps = wiring.get()
    return deps.accounts.session(header(headers, "x-trato-session"), deps.now_ms() // 1000)


def _can_remove_email(a: Account) -> bool:
    """Some passkey is older than the email, so removing it leaves a way in."""
    return any(c.id in a.email_keeps for c in a.credentials)


def _account_json(a: Account) -> Body:
    pinned = wiring.get().mediators.get(a.id, frozenset())
    creds = [
        {
            "id": c.id,
            "alg": c.alg,
            "signCount": c.sign_count,
            "fingerprint": (fp := key_fingerprint(c.public_key)),
            "pinned": fp in pinned,
        }
        for c in a.credentials
    ]
    email = None if a.email is None else mask_email(a.email)
    return {"id": a.id, "displayName": a.display_name, "createdAt": a.created_at, "credentials": creds, "email": email,
            "emailAt": a.email_at, "tourDone": a.tour_at is not None,
            "canRemoveEmail": a.email is not None and _can_remove_email(a)}  # fmt: skip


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


def _issue(kind: ChallengeKind, account_id: str, name: str, epoch: str = "") -> tuple[str, str]:
    deps = wiring.get()
    challenge, challenge_id = b64url_encode(secrets.token_bytes(32)), secrets.token_urlsafe(16)
    deps.accounts.put_challenge(challenge_id, kind, challenge, account_id, name, deps.now_ms() // 1000, epoch)
    return challenge_id, challenge


def _creation_options(
    kind: ChallengeKind, account_id: str, name: str, exclude: list[Credential], epoch: str = ""
) -> Response:
    rp = _rp()
    if rp is None:
        return _NO_ORIGIN
    challenge_id, challenge = _issue(kind, account_id, name, epoch)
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
    body: Body, kind: ChallengeKind, expected_account: str | None, epoch: str = ""
) -> tuple[str, str, Credential] | Response:
    """Verify a registration. Returns (accountId, displayName, credential) or an error response. A challenge made
    for a signed-in account must come from the epoch of the session finishing it."""
    deps, rp = wiring.get(), _rp()
    if rp is None:
        return _NO_ORIGIN
    try:
        cred = _parse_credential(body.get("credential"))
        ch = deps.accounts.take_challenge(str(body.get("challengeId", "")), kind, deps.now_ms() // 1000)
        if ch is None or (expected_account is not None and (ch.account_id, ch.epoch) != (expected_account, epoch)):
            return _BAD_CHALLENGE
        new = verify_registration(cred.client_data, cred.attestation_object, b64url_decode(ch.challenge), *rp)
        if b64url_encode(new.credential_id) != cred.id:
            raise WebAuthnError("credential id does not match the attestation")
    except WebAuthnError as e:
        return resp(400, {"error": "PASSKEY_REJECTED", "detail": e.reason})
    created = deps.now_ms() // 1000
    return (
        ch.account_id,
        ch.display_name,
        Credential(cred.id, new.alg, b64url_encode(new.cose_key), new.sign_count, created),
    )


def _start_session(
    account: Account, epoch: str | None = None, checks: Sequence[dict[str, Any]] = (), device: bool = False
) -> Response:
    """`epoch` is the one the sign-in read before checking its proof (default: the account's as given). With
    `device`, the answer also carries a device token: its own login limit on this phone."""
    deps = wiring.get()
    token, now_s = deps.new_token(), deps.now_ms() // 1000
    epoch = account.epoch if epoch is None else epoch
    deps.accounts.put_session(token, account.id, now_s, epoch, checks)
    body: Body = {"session": token, "account": _account_json(account)}
    if device:
        body["device"] = deps.new_token()
        deps.accounts.put_device(body["device"], account.id, epoch, now_s)
    return resp(200, body)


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
    return _start_session(deps.accounts.get(account.id) or account, epoch=account.epoch)


# ---- email and password (docs/design/email-accounts-and-hiding.md, section 1) ----
LOGIN_WINDOW_S, MAIL_WINDOW_S = 15 * 60, 3600
LOGIN_PER_EMAIL, LOGIN_PER_IP, MAILS_PER_INBOX, MAILS_PER_IP = 5, 20, 3, 10
LOGIN_PER_DEVICE, MAILS_PER_INBOX_ALL_IPS, EMAIL_LINKS_PER_ACCOUNT = 5, 10, 10
PROOFS_PER_SESSION, MAX_PASSKEYS = 5, 20
_SENT = resp(202, {"sent": True})
_TOO_MANY = resp(429, {"error": "RATE_LIMITED", "detail": "Demasiados intentos. Espera un rato e inténtalo de nuevo."})
_BAD_LOGIN = resp(401, {"error": "LOGIN_FAILED", "detail": "Correo o contraseña incorrectos."})
_BAD_CODE = resp(400, {"error": "CODE_INVALID", "detail": "Ese código no sirve. Revisa los números o pide uno nuevo."})
_BAD_LINK = resp(
    400, {"error": "LINK_INVALID", "detail": "Ese enlace ya no sirve. Pide uno nuevo en “¿Olvidaste tu contraseña?”."}
)
_BAD_EMAIL_LINK = resp(
    400, {"error": "LINK_INVALID", "detail": "Ese enlace ya no sirve. Pídelo otra vez desde Cuenta."}
)
_RETRY = resp(409, {"error": "RETRY", "detail": "Tu cuenta cambió mientras tanto. Inténtalo de nuevo."})
_TAKEN = resp(
    409,
    {"error": "EMAIL_EXISTS", "detail": "Ese correo ya tiene una cuenta, o tu cuenta ya tiene correo. Entra con él."},
)
_BAD_EMAIL = resp(400, {"error": "EMAIL_INVALID", "detail": "Escribe un correo válido, por ejemplo ana@correo.com."})
_IGNORE = "Si tú no lo pediste, ignora este mensaje."


def _mail(to: str, subject: str, body: str, code: str = "") -> None:
    """A failed send is logged without its content and never changes the answer, so the response cannot tell a
    real address from an invented one."""
    try:
        wiring.get().mailer.send(Mail(to, subject, body, code))
    except Exception as e:
        sys.stderr.write(f"mail not sent: {type(e).__name__}\n")


def _mail_code(email: str, code: str, what: str) -> None:
    _mail(
        email,
        f"Tu código de TratoSeguro: {code}",
        f"Usa este código para {what}: {code}\n\nVale 10 minutos y sirve una sola vez. {_IGNORE}",
        code,
    )


MailBudget = Literal["signup", "reset"]
MailVerdict = Literal["send", "caller-over", "inbox-over"]


def _inbox(email: str) -> str:
    """The address without its `+` tag: ana+1@x and ana+2@x land in one inbox, so they share one budget."""
    local, _, domain = email.rpartition("@")
    return f"{local.split('+', 1)[0]}@{domain}"


def _may_mail(budget: MailBudget, email: str, ip: str) -> MailVerdict:
    """Sign-up and reset mails have separate budgets per inbox, so strangers registering an owner's email cannot
    block the owner's reset. The IP is counted first, so a caller over its own limit burns no inbox's budget.
    Each budget counts per inbox and IP (over it, this caller is the one asking too much), then under a higher
    cap per inbox across IPs (docs/design/account-recovery.md)."""
    deps = wiring.get()
    now_s, who, inbox = deps.now_ms() // 1000, ip or "unknown", _inbox(email)
    if not deps.email.take("mail-ip", who, MAILS_PER_IP, MAIL_WINDOW_S, now_s):
        return "caller-over"
    if not deps.email.take(f"mail-{budget}", f"{inbox}#{who}", MAILS_PER_INBOX, MAIL_WINDOW_S, now_s):
        return "caller-over"
    if not deps.email.take(f"mail-{budget}-all", inbox, MAILS_PER_INBOX_ALL_IPS, MAIL_WINDOW_S, now_s):
        return "inbox-over"
    return "send"


def _may_mail_link(account_id: str, ip: str) -> bool:
    """Change and removal links count per IP, then per account: only a request with a proof gets here, so strangers
    registering the address cannot spend this budget (docs/design/account-recovery.md)."""
    deps = wiring.get()
    now_s, who = deps.now_ms() // 1000, ip or "unknown"
    if not deps.email.take("mail-ip", who, MAILS_PER_IP, MAIL_WINDOW_S, now_s):
        return False
    return deps.email.take("mail-link", account_id, EMAIL_LINKS_PER_ACCOUNT, MAIL_WINDOW_S, now_s)


def _credentials(body: Body) -> tuple[str, str] | Response:
    email = normalize_email(body.get("email"))
    if email is None:
        return _BAD_EMAIL
    problem = password_problem(body.get("password"), email)
    if problem is not None:
        return resp(400, {"error": "PASSWORD_INVALID", "detail": problem})
    return email, str(body["password"])


def _pending_id(body: Body) -> str | None:
    raw = body.get("pendingId")
    return raw if isinstance(raw, str) and 1 <= len(raw) <= 64 else None


def _mail_pending(email: str, code: str) -> None:
    """The code for a pending record, or a note when the email already has a verified owner: that record's verify
    can only answer 409, so its code is never mailed."""
    if wiring.get().email.get(email) is None:
        _mail_code(email, code, "confirmar tu correo")
        return
    _mail(
        email,
        "Ya tienes cuenta en TratoSeguro",
        f"Alguien quiso crear una cuenta con este correo, pero ya tienes una. Entra con tu correo y contraseña, "
        f"o usa “¿Olvidaste tu contraseña?”. {_IGNORE}",
    )


def _start_pending(email: str, pending: Pending) -> Response:
    """A real pending record whether or not the email has an owner, so resend does the same work in every case."""
    return resp(202, {"sent": True, "pendingId": _pend(email, pending)})


def _pend(email: str, pending: Pending) -> str:
    deps = wiring.get()
    pending_id, code = secrets.token_urlsafe(16), new_code()
    deps.email.put_pending(email, pending_id, pending, code, deps.now_ms() // 1000)
    _mail_pending(email, code)
    return pending_id


def _email_register(body: Body, ip: str) -> Response:
    """Always one mail and the same 202: a code for the new pending record, or a note to a verified owner."""
    name = _display_name(body)
    if name is None:
        return resp(400, {"error": "displayName must be 1 to 40 characters"})
    got = _credentials(body)
    if isinstance(got, dict):
        return got
    email, password = got
    hashed = hash_password(password)  # always paid, so a taken email costs the same as a new one
    if _may_mail("signup", email, ip) != "send":
        return _TOO_MANY
    return _start_pending(email, Pending(hashed, NewAccount(name)))


def _email_verify(body: Body) -> Response:
    """The code mailed for this browser's pending record makes the inbox's owner, and only then. A record made by a
    signed-in account links nothing once that account's epoch moved."""
    deps = wiring.get()
    email, pending_id = normalize_email(body.get("email")), _pending_id(body)
    if email is None or pending_id is None:
        return _BAD_CODE
    pending = deps.email.take_pending(email, pending_id, body.get("code"), deps.now_ms() // 1000)
    if pending is None:
        return _BAD_CODE
    replaces: str | None = None
    epoch = ""  # a new account has none
    match pending.claim:
        case NewAccount():
            account_id = secrets.token_urlsafe(16)
        case ExistingAccount(existing, epoch, replaces):
            account_id = existing
    new_epoch = secrets.token_urlsafe(12)
    try:
        deps.email.link(email, pending, account_id, deps.now_ms(), new_epoch)
    except StaleClaim:
        return _BAD_CODE
    except AccountConflict:
        return _TAKEN  # this person just proved they read the inbox, so saying so reveals nothing
    account = deps.accounts.get(account_id)
    if account is None:
        return _BAD_CODE
    # the epoch the link checked, or the one a change of email set: a rotation since kills this session too
    return _start_session(account, epoch=epoch if replaces is None else new_epoch, device=True)


def _email_resend(body: Body, ip: str) -> Response:
    """A new mail for a pending record this browser knows; nothing for an unknown one. The same 202 always."""
    deps = wiring.get()
    email = normalize_email(body.get("email"))
    if email is None:
        return _BAD_EMAIL
    if _may_mail("signup", email, ip) != "send":
        return _TOO_MANY
    pending_id, code = _pending_id(body), new_code()
    if pending_id is not None and deps.email.recode_pending(email, pending_id, code, deps.now_ms() // 1000):
        _mail_pending(email, code)
    return _SENT


def _password_forgot(body: Body, ip: str) -> Response:
    """Always the same 202: a one-time link for an owner, or a note that there is no account. When the inbox
    already got its ten mails this hour nothing more is sent, since each link it holds still works."""
    deps = wiring.get()
    email = normalize_email(body.get("email"))
    if email is None:
        return _BAD_EMAIL
    match _may_mail("reset", email, ip):
        case "caller-over":
            return _TOO_MANY
        case "inbox-over":
            return _SENT
        case "send":
            pass
    row = deps.email.get(email)
    account = None if row is None else deps.accounts.get(row.account_id)
    if account is not None:
        token = secrets.token_urlsafe(32)
        deps.email.put_reset_link(token, email, account.id, account.recovery, deps.now_ms() // 1000)
        _mail(
            email,
            "Cambia tu contraseña de TratoSeguro",
            f"Abre este enlace para elegir una contraseña nueva:\n{deps.web_origin}/#/restablecer/{token}\n\n"
            f"Vale 1 hora y sirve una sola vez. {_IGNORE}",
            token,
        )
    else:
        _mail(
            email,
            "No hay cuenta de TratoSeguro con este correo",
            f"Alguien pidió cambiar la contraseña de este correo, pero no tiene cuenta. Puedes crear una. {_IGNORE}",
        )
    return _SENT


def _known_device(body: Body, account_id: str | None, now_s: int) -> str | None:
    """The limit key of a device token this account issued in its current epoch, or None."""
    deps, token = wiring.get(), body.get("device")
    if account_id is None or not isinstance(token, str) or not 16 <= len(token) <= 128:
        return None
    bound = deps.accounts.device(token, now_s)
    account = None if bound is None or bound[0] != account_id else deps.accounts.get(account_id)
    return sha256_hex(token) if account is not None and bound == (account.id, account.epoch) else None


def _email_login(body: Body, ip: str) -> Response:
    """A phone that signed in before with the password counts its failures on its own device token; any other
    counts them on the email. Strangers' failures cannot lock the owner's known phone out."""
    deps = wiring.get()
    email, password = normalize_email(body.get("email")), body.get("password")
    if email is None or not isinstance(password, str) or len(password) > 1024:
        return _BAD_LOGIN
    now_s, who = deps.now_ms() // 1000, ip or "unknown"
    row = deps.email.get(email)
    device = _known_device(body, None if row is None else row.account_id, now_s)
    kind, key, most = "login-email", email, LOGIN_PER_EMAIL
    if device is not None:
        kind, key, most = "login-device", device, LOGIN_PER_DEVICE
    by_key = deps.email.take(kind, key, most, LOGIN_WINDOW_S, now_s)
    by_ip = deps.email.take("login-ip", who, LOGIN_PER_IP, LOGIN_WINDOW_S, now_s)
    if not (by_key and by_ip):
        return _TOO_MANY
    right = verify_password(password, DUMMY_HASH if row is None else row.password_hash)
    account = None if row is None or not right else deps.accounts.get(row.account_id)
    if row is None or account is None:
        return _BAD_LOGIN
    deps.email.refund(kind, key, LOGIN_WINDOW_S, now_s)  # a right password is not a failed try
    deps.email.refund("login-ip", who, LOGIN_WINDOW_S, now_s)
    try:  # only while the password is still the one checked: a reset in between wins
        return _start_session(account, checks=[deps.email.password_unchanged(email, row.password_hash)], device=True)
    except AccountConflict:
        return _BAD_LOGIN


def _password_reset(body: Body) -> Response:
    """The link proves the mailbox: new password, the passkeys added after this email was linked removed, every
    session and device signed out. Nothing to guess, so nothing to count. A link is bound to the mailbox (its email
    and the account's recovery generation), never to the session epoch, so a password holder rotating that cannot
    kill it. It works once: the reset rotates the generation, which kills it and every other link
    (docs/design/account-recovery.md)."""
    deps = wiring.get()
    token = body.get("token")
    if not isinstance(token, str) or not 20 <= len(token) <= 128:
        return _BAD_LINK
    seen = deps.email.reset_link(token, deps.now_ms() // 1000)
    if seen is None:
        return _BAD_LINK
    problem = password_problem(body.get("password"), seen.email)
    if problem is not None:
        return resp(400, {"error": "PASSWORD_INVALID", "detail": problem})
    hashed, link, epoch = hash_password(str(body["password"])), seen, ""
    for _ in range(3):  # a passkey added meanwhile makes the transaction retry with the fresh list
        account = deps.accounts.get(link.account_id)
        if account is None:
            return _BAD_LINK
        epoch = secrets.token_urlsafe(12)
        try:
            deps.email.reset(link, hashed, account, epoch)
            break
        except AccountConflict:
            moved = deps.accounts.get(link.account_id)
            if moved is None or (moved.recovery, moved.email) != (link.recovery, link.email):
                return _BAD_LINK  # another link was used, or the email was changed or removed since
    else:
        return _RETRY
    # The reset proves the mailbox: whoever spent this account's change and removal links (the password) is out.
    deps.email.clear("mail-link", link.account_id, MAIL_WINDOW_S, deps.now_ms() // 1000)
    fresh = deps.accounts.get(link.account_id)
    return _BAD_LINK if fresh is None else _start_session(fresh, epoch=epoch, device=True)


@dataclass(frozen=True, slots=True)
class Proven:
    """A proof that passed: `passkey` is the id of the asserted passkey and `public_key` its stored public key,
    both None for the password."""

    passkey: str | None
    public_key: str | None = None


_PROOF_REQUIRED = resp(
    403, {"error": "PROOF_REQUIRED", "detail": "Confirma que eres tú con tu contraseña o tu huella."}
)
_PROOF_INVALID = resp(
    403, {"error": "PROOF_INVALID", "detail": "No pudimos confirmar que eres tú. Revisa tu contraseña o usa tu huella."}
)


def _proof(account: Account, token: str, body: Body) -> Proven | Response:
    """What every change to how someone gets in carries in the same request: the account's current password, or
    an assertion of one of its passkeys over a sign-in challenge. A session alone never is one. Password proofs
    count per session, so a stranger, who has none of the owner's sessions, spends nothing of hers."""
    deps, raw = wiring.get(), body.get("proof")
    if not isinstance(raw, dict):
        return _PROOF_REQUIRED
    proof = cast(Body, raw)
    if "password" in proof:
        password, now_s = proof["password"], deps.now_ms() // 1000
        row = None if account.email is None else deps.email.get(account.email)
        if not isinstance(password, str) or len(password) > 1024 or row is None:
            return _PROOF_INVALID
        if not deps.email.take("proof", sha256_hex(token), PROOFS_PER_SESSION, LOGIN_WINDOW_S, now_s):
            return _TOO_MANY
        return Proven(None) if verify_password(password, row.password_hash) else _PROOF_INVALID
    rp = _rp()
    if rp is None:
        return _NO_ORIGIN
    try:
        cred = _parse_credential(proof.get("credential"))
        ch = deps.accounts.take_challenge(str(proof.get("challengeId", "")), "login", deps.now_ms() // 1000)
        stored = next((c for c in account.credentials if c.id == cred.id), None)
        if ch is None or stored is None:
            return _PROOF_INVALID
        key = StoredKey(stored.alg, b64url_decode(stored.public_key), stored.sign_count)
        count = verify_assertion(
            cred.client_data, cred.authenticator_data, cred.signature, b64url_decode(ch.challenge), *rp, key
        )
    except WebAuthnError:
        return _PROOF_INVALID
    return (
        Proven(stored.id, stored.public_key)
        if deps.accounts.bump_sign_count(account, stored, count)
        else _PROOF_INVALID
    )


def _older_than_email(account: Account, proven: Proven) -> bool:
    """A passkey the account had before its first email proves more than that mailbox does."""
    return proven.passkey is not None and proven.passkey in account.email_keeps


def _add_email(account: Account, epoch: str, token: str, body: Body, ip: str) -> Response:
    """An email and a password for an account without one: a pending record bound to this session's epoch."""
    if account.email is not None:
        return resp(409, {"error": "EMAIL_EXISTS", "detail": "Tu cuenta ya tiene un correo."})
    got = _credentials(body)
    if isinstance(got, dict):
        return got
    email, password = got
    hashed = hash_password(password)
    proven = _proof(account, token, body)
    if not isinstance(proven, Proven):
        return proven
    if _may_mail("signup", email, ip) != "send":
        return _TOO_MANY
    return _start_pending(email, Pending(hashed, ExistingAccount(account.id, epoch)))


def _start_change(link: EmailLink, change: NewEmail, ip: str) -> Response:
    """The code to the new address; its verify replaces the old one and rotates the epoch."""
    if _may_mail("signup", change.email, ip) != "send":
        return _TOO_MANY
    claim = ExistingAccount(link.account_id, link.epoch, link.email)
    pending_id = _pend(change.email, Pending(change.password_hash, claim))
    return resp(202, {"sent": True, "pendingId": pending_id, "email": change.email})


def _drop_email(account: Account, link: EmailLink) -> str | None:
    """Remove the email and the passkeys newer than it while the epoch is the link's and the passkeys are the ones in
    `account`; the new epoch, or None when either moved."""
    epoch = secrets.token_urlsafe(12)
    try:
        wiring.get().email.remove_email(account, link.email, link.epoch, epoch)
    except AccountConflict:
        return None
    return epoch


def _mail_email_link(link: EmailLink, ip: str) -> Response:
    """Only the current mailbox confirms moving or dropping it: a thief with the password but not the mailbox
    cannot, and the owner learns someone tried."""
    deps = wiring.get()
    if not _may_mail_link(link.account_id, ip):
        return _TOO_MANY
    token = secrets.token_urlsafe(32)
    deps.email.put_email_link(token, link, deps.now_ms() // 1000)
    what = (
        "quitar este correo y los accesos con huella que se agregaron después de él"
        if link.change is None
        else f"cambiar este correo por {mask_email(link.change.email)}"
    )
    _mail(
        link.email,
        "Confirma el cambio de correo de TratoSeguro",
        f"Alguien pidió {what} en tu cuenta de TratoSeguro. Si fuiste tú, ábrelo aquí para confirmarlo:\n"
        f"{deps.web_origin}/#/correo/{token}\n\nVale 1 hora y sirve una sola vez. Si no fuiste tú, alguien pudo "
        "entrar a tu cuenta: cambia tu contraseña con “¿Olvidaste tu contraseña?” y revisa tus accesos en Cuenta.",
        token,
    )
    return _SENT


def _change_email(account: Account, epoch: str, token: str, body: Body, ip: str) -> Response:
    if account.email is None:
        return resp(404, {"error": "EMAIL_NOT_FOUND", "detail": "Tu cuenta no tiene correo. Agrégalo primero."})
    got = _credentials(body)
    if isinstance(got, dict):
        return got
    email, password = got
    change = NewEmail(email, hash_password(password))
    proven = _proof(account, token, body)
    if not isinstance(proven, Proven):
        return proven
    link = EmailLink(account.id, epoch, account.email, change)
    return _start_change(link, change, ip) if _older_than_email(account, proven) else _mail_email_link(link, ip)


def _remove_email(account: Account, epoch: str, token: str, body: Body, ip: str) -> Response:
    """The email, its password and the passkeys added after it leave the account; every other device is signed out.
    Refused when no passkey is older than the email: nothing would be left to get in."""
    deps = wiring.get()
    if account.email is None:
        return resp(404, {"error": "EMAIL_NOT_FOUND", "detail": "Tu cuenta ya no tiene correo."})
    if not _can_remove_email(account):
        why = "Tus huellas se agregaron después de él y se irían con él, así que" if account.credentials else "Por eso"
        detail = (
            f"Tu correo es como recuperas tu cuenta. {why} no puedes quitarlo. "
            "Si quieres usar otro correo, usa “Cambiar correo”."
        )
        return resp(409, {"error": "LAST_ACCESS", "detail": detail})
    proven = _proof(account, token, body)
    if not isinstance(proven, Proven):
        return proven
    link = EmailLink(account.id, epoch, account.email, None)
    if not _older_than_email(account, proven):
        return _mail_email_link(link, ip)
    new_epoch = _drop_email(account, link)
    fresh = None if new_epoch is None else deps.accounts.get(account.id)
    return _RETRY if new_epoch is None or fresh is None else _start_session(fresh, epoch=new_epoch)


def _email_confirm(body: Body, ip: str) -> Response:
    """A link from the current mailbox: removes the email, or mails the code to the new one. Dead once used, after an
    hour, or once the epoch moved (a reset, a removal)."""
    deps, token = wiring.get(), body.get("token")
    if not isinstance(token, str) or not 20 <= len(token) <= 128:
        return _BAD_EMAIL_LINK
    link = deps.email.take_email_link(token, deps.now_ms() // 1000)
    account = None if link is None else deps.accounts.get(link.account_id)
    if link is None or account is None or account.epoch != link.epoch:
        return _BAD_EMAIL_LINK
    if link.change is not None:
        return _start_change(link, link.change, ip)
    return _BAD_EMAIL_LINK if _drop_email(account, link) is None else resp(200, {"removed": True})


def _logout(headers: dict[str, str]) -> Response:
    token = header(headers, "x-trato-session")
    if token:
        wiring.get().accounts.end_session(token)
    return resp(200, {})


def _my_deals(account_id: str, hidden: bool = False, flag_disputes: bool = False) -> list[Body]:
    """The account's deals. Hidden ones are left out, or are the only ones with `hidden`. A hidden deal whose
    version moved since it was hidden counts as visible again. `disputed` costs one query per deal, so only
    the list that shows it asks for it."""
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
                **({"disputed": "DisputeOpened" in deps.store.events(link.deal_id)} if flag_disputes else {}),
            }
        )
    return out


_DEAL_PATH = re.compile(r"^/me/deals/([0-9a-f]{32})/(hide|unhide)$")


def _holds_balance(deal_id: str) -> bool:
    """True while the deal's ledger holds money for anyone: escrow, late funds, or a payable to either party."""
    deps = wiring.get()
    owned = {hold(deal_id), late_funds(deal_id), payable(deal_id, "BUYER"), payable(deal_id, "SELLER")}
    return any(amount != ZERO for account, amount in balances(deps.store.ledger(deal_id)).items() if account in owned)


def _hide(account_id: str, deal_id: str, hide: bool) -> Response:
    """Hide or unhide one deal for this account only. The deal, its ledger and the other party are untouched.
    If money arrives right after the check, the version moves and the deal shows again by itself."""
    deps = wiring.get()
    loaded = deps.store.load(deal_id)
    if loaded is None or not any(link.deal_id == deal_id for link in deps.accounts.linked_deals(account_id)):
        return resp(404, {"error": "DEAL_NOT_FOUND", "detail": "this deal is not in your account"})
    deal = loaded[0]
    if hide and (can_hold_money(deal.state) or _holds_balance(deal_id)):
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
    done = [d for d in deals if d["state"] in (Closed.__name__, Expired.__name__, Cancelled.__name__)]
    held = sum(int(d["held"]) for d in deals if d not in done)
    stats = {"active": len(deals) - len(done), "closed": len(done), "protectedAmount": to_decimal_string(Mxn(held))}
    listed = {"mediator": True} if account.id in wiring.get().mediators else {}
    return resp(
        200, {"account": {**_account_json(account), **listed}, "stats": stats, "profile": _profile_json(account)}
    )


def _profile_json(a: Account) -> Body:
    """The profile as the screens see it. The CLABE is only ever its bank and last 4 digits; the phone is the owner's
    own and is never verified."""
    return {
        "legalName": a.legal_name,
        "phone": None if a.phone is None else {"number": a.phone, "verified": False},
        "clabe": None if a.payout_clabe is None else mask_clabe(a.payout_clabe),
        "privacy": None if a.privacy_version is None else {"version": a.privacy_version, "at": a.privacy_at},
    }


def _profile_answer(account_id: str, fallback: Account) -> Response:
    return resp(200, {"profile": _profile_json(wiring.get().accounts.get(account_id) or fallback)})


def _set_profile(account: Account, body: Body) -> Response:
    name = normalize_legal_name(body.get("legalName"))
    if name is None:
        return resp(
            400,
            {"error": "LEGAL_NAME_INVALID", "detail": "Escribe tu nombre completo, como aparece en tu identificación: "
             "de 2 a 120 letras, sin números ni símbolos."},
        )  # fmt: skip
    keep_phone, phone = "phone" not in body, None
    raw_phone = body.get("phone")
    if not keep_phone and raw_phone not in (None, ""):
        phone = normalize_phone(raw_phone)
        if phone is None:
            return resp(
                400, {"error": "PHONE_INVALID", "detail": "Escribe un celular de 10 números, por ejemplo 8112345678."}
            )
    wiring.get().accounts.set_profile(account.id, name, phone, keep_phone=keep_phone)
    return _profile_answer(account.id, account)


def _payout(account: Account, epoch: str, token: str, body: Body, remove: bool) -> Response:
    """Set or remove the payout CLABE. A session alone is never enough: money would go where a thief says, so the
    same proof as an access change rides in the request. The account's mailbox hears of it, with the last 4 digits."""
    deps = wiring.get()
    clabe = None if remove else body.get("clabe")
    if remove and account.payout_clabe is None:
        return resp(404, {"error": "PAYOUT_NOT_FOUND", "detail": "Tu cuenta no tiene una CLABE guardada."})
    if not remove:
        problem = clabe_problem(clabe)
        if problem is not None:
            return resp(400, {"error": "CLABE_INVALID", "detail": problem})
    proven = _proof(account, token, body)
    if not isinstance(proven, Proven):
        return proven
    try:
        deps.accounts.set_payout(account.id, None if remove else str(clabe), epoch)
    except AccountConflict:
        return _RETRY
    if account.email is not None:
        shown = account.payout_clabe if remove else str(clabe)
        last4 = "" if shown is None else shown[-4:]
        what = (
            f"Quitaron la CLABE para cobrar que terminaba en {last4} de tu cuenta."
            if remove
            else f"Ahora tus cobros llegarán a la CLABE que termina en {last4}."
        )
        _mail(
            account.email,
            "Cambió tu cuenta para cobrar en TratoSeguro",
            f"{what} Si fuiste tú, no tienes que hacer nada. Si no fuiste tú, alguien pudo entrar a tu cuenta: "
            "cambia tu contraseña con “¿Olvidaste tu contraseña?” y revisa tus accesos en Cuenta.",
        )
    return _profile_answer(account.id, account)


def _accept_privacy(account: Account, body: Body) -> Response:
    if body.get("version") != PRIVACY_VERSION:
        detail = "El aviso de privacidad cambió. Léelo de nuevo para aceptarlo."
        return resp(400, {"error": "PRIVACY_VERSION_STALE", "detail": detail, "version": PRIVACY_VERSION})
    deps = wiring.get()
    deps.accounts.accept_privacy(account.id, PRIVACY_VERSION, deps.now_ms())
    return _profile_answer(account.id, account)


def _remove_device(account: Account, token: str, body: Body) -> Response:
    """Remove one passkey. The epoch rotates, so every other device is signed out; this one gets a session at the
    new epoch. The only way into an account without email cannot be removed."""
    deps, cred_id = wiring.get(), body.get("id")
    if not isinstance(cred_id, str) or not any(c.id == cred_id for c in account.credentials):
        return resp(404, {"error": "PASSKEY_NOT_FOUND", "detail": "Ese acceso ya no está en tu cuenta."})
    if account.email is None and len(account.credentials) == 1:
        return resp(409, {"error": "LAST_ACCESS", "detail": "Es tu única forma de entrar. Agrega otra antes."})
    proven = _proof(account, token, body)
    if not isinstance(proven, Proven):
        return proven
    epoch = secrets.token_urlsafe(12)
    try:
        deps.accounts.remove_credential(account, cred_id, epoch)
    except AccountConflict:
        return _RETRY
    fresh = deps.accounts.get(account.id)
    return resp(401, {"error": "SESSION_INVALID"}) if fresh is None else _start_session(fresh, epoch=epoch)


def handle(
    method: str, path: str, body: Body, headers: dict[str, str], ip: str = "", query: dict[str, str] | None = None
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
    if method == "POST" and path == "/auth/email/register":
        return _email_register(body, ip)
    if method == "POST" and path == "/auth/email/verify":
        return _email_verify(body)
    if method == "POST" and path == "/auth/email/resend":
        return _email_resend(body, ip)
    if method == "POST" and path == "/auth/email/login":
        return _email_login(body, ip)
    if method == "POST" and path == "/auth/password/forgot":
        return _password_forgot(body, ip)
    if method == "POST" and path == "/auth/password/reset":
        return _password_reset(body)
    if method == "POST" and path == "/auth/email/confirm":
        return _email_confirm(body, ip)
    if method == "POST" and path == "/auth/logout":
        return _logout(headers)
    if not (path == "/me" or path.startswith("/me/")):
        return None
    found = _session(headers)
    account = None if found is None else deps.accounts.get(found.account_id)
    if found is None or account is None:
        return resp(401, {"error": "SESSION_INVALID", "detail": "send X-Trato-Session; sign in again"})
    token = header(headers, "x-trato-session")
    if method == "GET" and path == "/me":
        return _me(account)
    if method == "POST" and path == "/me":
        name = _display_name(body)
        if name is None:
            return resp(400, {"error": "displayName must be 1 to 40 characters"})
        deps.accounts.rename(account.id, name)
        return resp(200, {"account": _account_json(deps.accounts.get(account.id) or account)})
    if method == "POST" and path == "/me/tour":
        if body.get("done") is not True:
            return resp(400, {"error": 'send {"done": true}'})
        deps.accounts.finish_tour(account.id, deps.now_ms())
        return resp(200, {"account": _account_json(deps.accounts.get(account.id) or account)})
    if method == "GET" and path == "/me/deals":
        shown = _my_deals(account.id, hidden=(query or {}).get("hidden") == "1", flag_disputes=True)
        return resp(200, {"deals": [{k: v for k, v in d.items() if k != "held"} for d in shown]})
    if method == "POST" and path == "/me/email":
        return _add_email(account, found.epoch, token, body, ip)
    if method == "POST" and path == "/me/email/change":
        return _change_email(account, found.epoch, token, body, ip)
    if method == "POST" and path == "/me/email/remove":
        return _remove_email(account, found.epoch, token, body, ip)
    hiding = _DEAL_PATH.match(path)
    if method == "POST" and hiding:
        return _hide(account.id, hiding.group(1), hiding.group(2) == "hide")
    if method == "GET" and path == "/me/devices":
        devices = [{"id": c.id, "alg": c.alg, "createdAt": c.created_at} for c in account.credentials]
        return resp(200, {"devices": devices})
    if method == "POST" and path == "/me/devices/remove":
        return _remove_device(account, token, body)
    if method == "POST" and path == "/me/devices/options":
        if len(account.credentials) >= MAX_PASSKEYS:
            return resp(409, {"error": "TOO_MANY_PASSKEYS", "detail": "Quita un acceso antes de agregar otro."})
        return _creation_options("device", account.id, account.display_name, list(account.credentials), found.epoch)
    if method == "POST" and path == "/me/devices/verify":
        made = _new_credential(body, "device", account.id, found.epoch)
        if isinstance(made, dict):
            return made
        proven = _proof(account, token, body)
        if not isinstance(proven, Proven):
            return proven
        try:  # only in the epoch this session was checked against: an add racing a reset loses
            deps.accounts.add_credential(account.id, made[2], found.epoch)
        except AccountConflict:
            if _session(headers) is None:
                return resp(401, {"error": "SESSION_INVALID", "detail": "sign in again"})
            return resp(409, {"error": "CREDENTIAL_EXISTS", "detail": "this passkey is already registered"})
        return resp(200, {"account": _account_json(deps.accounts.get(account.id) or account)})
    if method == "PATCH" and path == "/me/profile":
        return _set_profile(account, body)
    if method in ("PUT", "DELETE") and path == "/me/payout":
        return _payout(account, found.epoch, token, body, remove=method == "DELETE")
    if method == "POST" and path == "/me/privacy":
        return _accept_privacy(account, body)
    return resp(404, {"error": "no such route"})
