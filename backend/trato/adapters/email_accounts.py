"""Email and password on the deal table (design: docs/design/email-accounts-and-hiding.md, section 1).

pk                          sk              what
EMAIL#<email>               META            accountId, passwordHash, verifiedAt; written only by a right verify
PENDING#<sha256(email)>     <pendingId>     passwordHash, displayName | accountId, codeHash, tries, expires, ttl
CODE#<sha256(email)>        RESET           codeHash, tries, expires, ttl (only for an email with an owner; the
                                            wrong tries are also limited per IP by the routes)
RATE#<kind>#<key>           <window start>  count, ttl

Only a verified email owns an address: a registration is a pending record until someone types the code
mailed for that very record. Nothing here holds a password, a code or a token in clear. DynamoDB TTL deletes
lazily, so reads also check the times."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

from trato.adapters.accounts import Account, AccountConflict, _code, sha256_hex
from trato.adapters.passwords import code_hash
from trato.adapters.store import _item, _plain

CODE_TTL_S = 10 * 60
PENDING_TTL_S = 24 * 3600
MAX_TRIES = 5
RESET_MAX_TRIES = 10  # in total; the routes allow 5 per IP, so one stranger cannot burn the owner's code
CONDITION_FAILED = "ConditionalCheckFailedException"


@dataclass(frozen=True, slots=True)
class EmailRow:
    account_id: str
    password_hash: str


@dataclass(frozen=True, slots=True)
class NewAccount:
    display_name: str


@dataclass(frozen=True, slots=True)
class ExistingAccount:
    """A signed-in passkey account adding an email and a password."""

    account_id: str


Claim = NewAccount | ExistingAccount


@dataclass(frozen=True, slots=True)
class Pending:
    password_hash: str
    claim: Claim


class EmailStore:
    def __init__(self, table: str, client: Any) -> None:
        self.table, self.db = table, client

    # ---- verified owners ----
    def get(self, email: str) -> EmailRow | None:
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"EMAIL#{email}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        return EmailRow(str(it["accountId"]), str(it["passwordHash"]))

    def link(self, email: str, pending: Pending, account_id: str, now_ms: int) -> None:
        """Make the inbox's owner: the email row and its account, together or not at all. AccountConflict when
        the email already has an owner, or the passkey account already has an email."""
        row = {"pk": f"EMAIL#{email}", "sk": "META", "accountId": account_id,
               "passwordHash": pending.password_hash, "createdAt": now_ms, "verifiedAt": now_ms}  # fmt: skip
        account_key = _item({"pk": f"ACCOUNT#{account_id}", "sk": "META"})
        match pending.claim:
            case NewAccount(name):
                account = {"pk": f"ACCOUNT#{account_id}", "sk": "META", "displayName": name, "createdAt": now_ms,
                           "credentials": [], "email": email}  # fmt: skip
                second = self._put(account)
            case ExistingAccount():
                second = {
                    "Update": {
                        "TableName": self.table,
                        "Key": account_key,
                        "UpdateExpression": "SET email = :e",
                        "ConditionExpression": "attribute_exists(pk) AND attribute_not_exists(email)",
                        "ExpressionAttributeValues": _item({":e": email}),
                    }
                }
        self._transact([self._put(row), second])

    def password_unchanged(self, email: str, password_hash: str) -> dict[str, Any]:
        """A condition for another transaction: the password is still the one a sign-in just checked."""
        return {
            "ConditionCheck": {
                "TableName": self.table,
                "Key": _item({"pk": f"EMAIL#{email}", "sk": "META"}),
                "ConditionExpression": "passwordHash = :h",
                "ExpressionAttributeValues": _item({":h": password_hash}),
            }
        }

    def reset(self, email: str, password_hash: str, account: Account, epoch: str) -> None:
        """A reset proves the mailbox: the new password, a new epoch and no passkeys, together or not at all.
        AccountConflict when a passkey was added since `account` was read."""
        account_key = _item({"pk": f"ACCOUNT#{account.id}", "sk": "META"})
        ops: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"EMAIL#{email}", "sk": "META"}),
                    "UpdateExpression": "SET passwordHash = :h",
                    "ConditionExpression": "attribute_exists(pk)",
                    "ExpressionAttributeValues": _item({":h": password_hash}),
                }
            },
            {
                "Update": {
                    "TableName": self.table,
                    "Key": account_key,
                    "UpdateExpression": "SET epoch = :e, credentials = :none",
                    "ConditionExpression": "attribute_exists(pk) AND size(credentials) = :n",
                    "ExpressionAttributeValues": _item({":e": epoch, ":none": [], ":n": len(account.credentials)}),
                }
            },
            *(
                {"Delete": {"TableName": self.table, "Key": _item({"pk": f"CRED#{c.id}", "sk": "META"})}}
                for c in account.credentials
            ),
        ]
        self._transact(ops)

    # ---- pending registrations: one per register or /me/email, never blocking another ----
    def put_pending(self, email: str, pending_id: str, pending: Pending, code: str, now_s: int) -> None:
        match pending.claim:
            case NewAccount(name):
                whose: dict[str, Any] = {"displayName": name}
            case ExistingAccount(account_id):
                whose = {"accountId": account_id}
        row = {"pk": f"PENDING#{_digest(email)}", "sk": pending_id, "passwordHash": pending.password_hash,
               **whose, **_fresh(email, code, now_s, now_s + PENDING_TTL_S), "ttl": now_s + PENDING_TTL_S}  # fmt: skip
        self.db.put_item(TableName=self.table, Item=_item(row), ConditionExpression="attribute_not_exists(pk)")

    def recode_pending(self, email: str, pending_id: str, code: str, now_s: int) -> bool:
        """A new code for a live pending record, valid no longer than the record; False (and nothing written) for an
        unknown or expired one."""
        key = _item({"pk": f"PENDING#{_digest(email)}", "sk": pending_id})
        r = self.db.get_item(TableName=self.table, Key=key, ConsistentRead=True)
        if "Item" not in r:
            return False
        ttl = int(_plain(r["Item"])["ttl"])
        fresh = _fresh(email, code, now_s, ttl)
        try:
            self.db.update_item(
                TableName=self.table,
                Key=key,
                UpdateExpression="SET codeHash = :h, tries = :zero, expires = :exp",
                ConditionExpression="#t = :ttl AND #t > :now",
                ExpressionAttributeNames={"#t": "ttl"},
                ExpressionAttributeValues=_item(
                    {":h": fresh["codeHash"], ":zero": 0, ":exp": fresh["expires"], ":ttl": ttl, ":now": now_s}
                ),
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return False
        return True

    def take_pending(self, email: str, pending_id: str, code: object, now_s: int) -> Pending | None:
        """The pending record, consumed, when `code` is the one mailed for it; None otherwise."""
        it = self._take({"pk": f"PENDING#{_digest(email)}", "sk": pending_id}, email, code, now_s, MAX_TRIES)
        if it is None:
            return None
        claim: Claim = (
            ExistingAccount(str(it["accountId"])) if "accountId" in it else NewAccount(str(it["displayName"]))
        )
        return Pending(str(it["passwordHash"]), claim)

    # ---- reset codes: hashed, short-lived, ten tries in total, one use ----
    def put_reset_code(self, email: str, code: str, now_s: int) -> None:
        """A new code replaces the old one and resets its tries."""
        ttl = now_s + CODE_TTL_S
        row = {"pk": f"CODE#{_digest(email)}", "sk": "RESET", **_fresh(email, code, now_s, ttl), "ttl": ttl}
        self.db.put_item(TableName=self.table, Item=_item(row))

    def take_reset_code(self, email: str, code: object, now_s: int) -> bool:
        key = {"pk": f"CODE#{_digest(email)}", "sk": "RESET"}
        return self._take(key, email, code, now_s, RESET_MAX_TRIES) is not None

    def _take(self, key: dict[str, str], email: str, code: object, now_s: int, most: int) -> dict[str, Any] | None:
        """The try is counted before the code is compared, in one conditional write, so parallel guesses cannot
        beat the limit. A right code is deleted in the same breath it is accepted: it works once. A row past its
        `ttl` is dead even while DynamoDB has not deleted it yet."""
        try:
            r = self.db.update_item(
                TableName=self.table,
                Key=_item(key),
                UpdateExpression="SET tries = tries + :one",
                ConditionExpression="attribute_exists(pk) AND tries < :max AND expires > :now AND #t > :now",
                ExpressionAttributeNames={"#t": "ttl"},
                ExpressionAttributeValues=_item({":one": 1, ":max": most, ":now": now_s}),
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return None
        it = _plain(r["Attributes"])
        if not isinstance(code, str) or it["codeHash"] != code_hash(email, code):
            return None
        try:
            self.db.delete_item(
                TableName=self.table,
                Key=_item(key),
                ConditionExpression="codeHash = :h",
                ExpressionAttributeValues=_item({":h": code_hash(email, code)}),
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return None  # another request used it first
        return it

    # ---- rate limits: fixed windows, counted before the work so parallel requests cannot slip past ----
    def take(self, kind: str, key: str, limit: int, window_s: int, now_s: int) -> bool:
        """Count one use. False when this use is over `limit` in the current window."""
        start = now_s // window_s * window_s
        r = self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"RATE#{kind}#{key}", "sk": str(start)}),
            UpdateExpression="ADD #c :one SET #t = :ttl",
            ExpressionAttributeNames={"#c": "count", "#t": "ttl"},
            ExpressionAttributeValues=_item({":one": 1, ":ttl": start + window_s}),
            ReturnValues="UPDATED_NEW",
        )
        return int(_plain(r["Attributes"])["count"]) <= limit

    def refund(self, kind: str, key: str, window_s: int, now_s: int) -> None:
        """Give back a use (a login that turned out right is not a failure)."""
        start = now_s // window_s * window_s
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"RATE#{kind}#{key}", "sk": str(start)}),
            UpdateExpression="ADD #c :minus",
            ExpressionAttributeNames={"#c": "count"},
            ExpressionAttributeValues=_item({":minus": -1}),
        )

    # ---- plumbing ----
    def _put(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"Put": {"TableName": self.table, "Item": _item(row), "ConditionExpression": "attribute_not_exists(pk)"}}

    def _transact(self, ops: list[dict[str, Any]]) -> None:
        try:
            self.db.transact_write_items(TransactItems=ops)
        except ClientError as e:
            if _code(e) != "TransactionCanceledException":
                raise
            raise AccountConflict(
                ",".join(str(r.get("Code")) for r in e.response.get("CancellationReasons", []))
            ) from e


def _fresh(email: str, code: str, now_s: int, ttl: int) -> dict[str, Any]:
    """A code valid 10 minutes, and never past the `ttl` of the row that holds it."""
    return {"codeHash": code_hash(email, code), "tries": 0, "expires": min(now_s + CODE_TTL_S, ttl)}


def _digest(email: str) -> str:
    return sha256_hex(email)
