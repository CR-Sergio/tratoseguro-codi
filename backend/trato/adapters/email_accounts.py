"""Email and password on the deal table (design: docs/design/email-accounts-and-hiding.md, section 1).

pk                      sk              what
EMAIL#<email>           META            accountId, passwordHash, createdAt, verifiedAt? (one account per email)
CODE#<sha256(email)>    VERIFY|RESET    codeHash, tries, ttl
RATE#<kind>#<key>       <window start>  count, ttl

Nothing here holds a password, a code or a token in clear. DynamoDB TTL deletes lazily, so reads also check `ttl`."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from botocore.exceptions import ClientError

from trato.adapters.accounts import AccountConflict, _code, sha256_hex
from trato.adapters.passwords import code_hash
from trato.adapters.store import _item, _plain

CODE_TTL_S = 10 * 60
MAX_TRIES = 5
CodeKind = Literal["VERIFY", "RESET"]
CONDITION_FAILED = "ConditionalCheckFailedException"


@dataclass(frozen=True, slots=True)
class EmailRow:
    account_id: str
    password_hash: str
    verified: bool


class EmailStore:
    def __init__(self, table: str, client: Any) -> None:
        self.table, self.db = table, client

    # ---- email rows ----
    def get(self, email: str) -> EmailRow | None:
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"EMAIL#{email}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        return EmailRow(str(it["accountId"]), str(it["passwordHash"]), "verifiedAt" in it)

    def create_with_account(self, email: str, account_id: str, name: str, password_hash: str, now_ms: int) -> None:
        """A new unverified account and its email, together or not at all. AccountConflict if the email is taken."""
        account = {"pk": f"ACCOUNT#{account_id}", "sk": "META", "displayName": name, "createdAt": now_ms,
                   "credentials": [], "email": email}  # fmt: skip
        self._transact([self._put(account), self._put(self._email_row(email, account_id, password_hash, now_ms))])

    def create_for_account(self, email: str, account_id: str, password_hash: str, now_ms: int) -> None:
        """An unverified email for an account that already exists (a passkey account). AccountConflict if taken."""
        row = self._put(self._email_row(email, account_id, password_hash, now_ms))
        guard = {
            "ConditionCheck": {
                "TableName": self.table,
                "Key": _item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
                "ConditionExpression": "attribute_exists(pk) AND attribute_not_exists(email)",
            }
        }
        self._transact([row, guard])

    def verify(self, email: str, account_id: str, now_ms: int) -> None:
        """Mark the email verified and show it on the account. Idempotent."""
        self._transact(
            [
                {
                    "Update": {
                        "TableName": self.table,
                        "Key": _item({"pk": f"EMAIL#{email}", "sk": "META"}),
                        "UpdateExpression": "SET verifiedAt = if_not_exists(verifiedAt, :now)",
                        "ConditionExpression": "attribute_exists(pk)",
                        "ExpressionAttributeValues": _item({":now": now_ms}),
                    }
                },
                {
                    "Update": {
                        "TableName": self.table,
                        "Key": _item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
                        "UpdateExpression": "SET email = :e",
                        "ConditionExpression": "attribute_exists(pk)",
                        "ExpressionAttributeValues": _item({":e": email}),
                    }
                },
            ]
        )

    def set_password(self, email: str, password_hash: str) -> None:
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"EMAIL#{email}", "sk": "META"}),
            UpdateExpression="SET passwordHash = :h",
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues=_item({":h": password_hash}),
        )

    # ---- codes: hashed, short-lived, five tries, one use ----
    def put_code(self, email: str, kind: CodeKind, code: str, now_s: int) -> None:
        """A new code replaces the old one and resets its tries."""
        row = {"pk": f"CODE#{_digest(email)}", "sk": kind, "codeHash": code_hash(email, code), "tries": 0,
               "ttl": now_s + CODE_TTL_S}  # fmt: skip
        self.db.put_item(TableName=self.table, Item=_item(row))

    def take_code(self, email: str, kind: CodeKind, code: object, now_s: int) -> bool:
        """The try is counted before the code is compared, in one conditional write, so parallel guesses cannot
        beat the limit. A right code is deleted in the same breath it is accepted: it works once."""
        key = _item({"pk": f"CODE#{_digest(email)}", "sk": kind})
        try:
            r = self.db.update_item(
                TableName=self.table,
                Key=key,
                UpdateExpression="SET tries = tries + :one",
                ConditionExpression="attribute_exists(pk) AND tries < :max AND #t > :now",
                ExpressionAttributeNames={"#t": "ttl"},
                ExpressionAttributeValues=_item({":one": 1, ":max": MAX_TRIES, ":now": now_s}),
                ReturnValues="ALL_NEW",
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return False
        if not isinstance(code, str) or _plain(r["Attributes"])["codeHash"] != code_hash(email, code):
            return False
        try:
            self.db.delete_item(
                TableName=self.table,
                Key=key,
                ConditionExpression="codeHash = :h",
                ExpressionAttributeValues=_item({":h": code_hash(email, code)}),
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return False  # another request used it first
        return True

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
    def _email_row(self, email: str, account_id: str, password_hash: str, now_ms: int) -> dict[str, Any]:
        return {"pk": f"EMAIL#{email}", "sk": "META", "accountId": account_id, "passwordHash": password_hash,
                "createdAt": now_ms}  # fmt: skip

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


def _digest(email: str) -> str:
    return sha256_hex(email)
