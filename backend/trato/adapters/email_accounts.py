"""Email and password on the deal table (design: docs/design/email-accounts-and-hiding.md, section 1).

pk                          sk              what
EMAIL#<email>               META            accountId, passwordHash, verifiedAt; written only by a right verify
PENDING#<sha256(email)>     <pendingId>     passwordHash, displayName | accountId + epoch + replaces?, codeHash,
                                            tries, expires, ttl
RESET#<sha256(token)>       META            email, accountId, recovery, ttl (a reset link: one hour; bound to the
                                            mailbox, not the session epoch; the reset rotates `recovery`, so
                                            each link works once)
EMAILCHG#<sha256(token)>    META            accountId, epoch, email, newEmail? + passwordHash?, ttl (a link to the
                                            current address that confirms removing or changing it; one hour, one use)
RATE#<kind>#<key>           <window start>  count, ttl

Only a verified email owns an address: a registration is a pending record until someone types the code
mailed for that very record. Nothing here holds a password, a code or a token in clear. A reset link and a
pending record made by a signed-in account is bound to the account's epoch; a reset link to its `recovery`
generation and its email (docs/design/account-recovery.md).
DynamoDB TTL deletes lazily, so reads also check the times."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from botocore.exceptions import ClientError

from trato.adapters.accounts import Account, AccountConflict, AccountStore, _code, epoch_is, sha256_hex
from trato.adapters.passwords import code_hash
from trato.adapters.store import _item, _plain

CODE_TTL_S = 10 * 60
PENDING_TTL_S = 24 * 3600
RESET_LINK_TTL_S = 3600
MAX_TRIES = 5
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
    """A signed-in account adding an email and a password, or replacing its email (`replaces`). `epoch` is the one
    of the session that asked: once the account's epoch moves, the record links nothing."""

    account_id: str
    epoch: str = ""
    replaces: str | None = None


Claim = NewAccount | ExistingAccount


@dataclass(frozen=True, slots=True)
class NewEmail:
    email: str
    password_hash: str


@dataclass(frozen=True, slots=True)
class EmailLink:
    """Confirms, from the current mailbox, removing the email (`change` None) or replacing it."""

    account_id: str
    epoch: str
    email: str
    change: NewEmail | None


@dataclass(frozen=True, slots=True)
class ResetLink:
    """Bound to the mailbox: the email it was sent to and the account's `recovery` then. Passkeys, password proofs
    and sign-ins never move either, so a password holder cannot kill it."""

    email: str
    account_id: str
    recovery: str


class StaleClaim(Exception):
    """A pending record of a signed-in account whose epoch moved since: a reset or a removal cancelled it."""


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

    def link(self, email: str, pending: Pending, account_id: str, now_ms: int, new_epoch: str = "") -> None:
        """Make the inbox's owner: the email row and its account, together or not at all. The account remembers
        which passkeys it had when its first email was linked (`emailKeeps`): a reset through this mailbox removes only
        newer ones. A change of email inherits that list, so a passkey planted before the change stays newer.
        AccountConflict when the email already has an owner, or the account's email is not the one the claim
        expects; StaleClaim when the account's epoch moved since the claim was made. A change of email also
        rotates the epoch and the recovery generation to `new_epoch` (fresh, so both move): the new mailbox proved
        itself, and a reset link to the old one stays dead even if that address comes back."""
        row = {"pk": f"EMAIL#{email}", "sk": "META", "accountId": account_id,
               "passwordHash": pending.password_hash, "createdAt": now_ms, "verifiedAt": now_ms}  # fmt: skip
        match pending.claim:
            case NewAccount(name):
                account = {"pk": f"ACCOUNT#{account_id}", "sk": "META", "displayName": name, "createdAt": now_ms,
                           "credentials": [], "email": email, "emailAt": now_ms, "emailKeeps": []}  # fmt: skip
                self._transact([self._put(row), self._put(account)])
            case ExistingAccount(_, epoch, replaces):
                # A passkey added after this read is missing from `emailKeeps`, so it counts as newer: the safe side.
                # The epoch condition below makes `current` the account the write lands on.
                current = AccountStore(self.table, self.db).get(account_id)
                if current is None:
                    keeps: list[str] = []
                elif replaces is None:
                    keeps = [c.id for c in current.credentials]
                else:
                    keeps = list(current.email_keeps)
                try:
                    self._transact(self._link_existing(row, account_id, keeps, epoch, replaces, now_ms, new_epoch))
                except AccountConflict:
                    now = AccountStore(self.table, self.db).get(account_id)
                    if now is not None and now.epoch != epoch:
                        raise StaleClaim(account_id) from None
                    raise

    def _link_existing(
        self,
        row: dict[str, Any],
        account_id: str,
        keeps: list[str],
        epoch: str,
        replaces: str | None,
        now_ms: int,
        new_epoch: str,
    ) -> list[dict[str, Any]]:
        """Only while the account's email is the one the claim expects and its epoch the one the claim was made in."""
        same, values = epoch_is(epoch)
        had = "attribute_not_exists(email)" if replaces is None else "email = :old"
        update = "SET email = :e, emailAt = :t, emailKeeps = :k" + (
            ", epoch = :new, recovery = :new" if replaces else ""
        )
        values = {":e": row["pk"].removeprefix("EMAIL#"), ":t": now_ms, ":k": keeps, **values,
                  **({":old": replaces, ":new": new_epoch} if replaces else {})}  # fmt: skip
        ops: list[dict[str, Any]] = [
            self._put(row),
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
                    "UpdateExpression": update,
                    "ConditionExpression": f"attribute_exists(pk) AND {had} AND {same}",
                    "ExpressionAttributeValues": _item(values),
                }
            },
        ]
        if replaces is not None:
            ops.append(self._delete_email(replaces, account_id))
        return ops

    def _delete_email(self, email: str, account_id: str) -> dict[str, Any]:
        return {
            "Delete": {
                "TableName": self.table,
                "Key": _item({"pk": f"EMAIL#{email}", "sk": "META"}),
                "ConditionExpression": "accountId = :a",
                "ExpressionAttributeValues": _item({":a": account_id}),
            }
        }

    def remove_email(self, account: Account, email: str, epoch: str, new_epoch: str) -> None:
        """The email and its password leave the account with every passkey registered after it, as a reset removes
        them, and the epoch and `recovery` rotate to `new_epoch` (fresh: a reset link to this address stays dead if it
        is linked again). What stays is older than the email, so the next first email may count every passkey as older.
        Only while the epoch is still `epoch` and the passkeys are the ones in `account`. AccountConflict otherwise.
        Only the dropped entries are removed, each by its place and id: the kept ones are not written back, so a sign
        count bumped after `account` was read (the proof's) stays."""
        dropped = [(i, c) for i, c in enumerate(account.credentials) if c.id not in account.email_keeps]
        removed = [c for _, c in dropped]
        same, values = epoch_is(epoch)
        update = "REMOVE " + ", ".join(["email", "emailAt", "emailKeeps", *(f"credentials[{i}]" for i, _ in dropped)])
        ids = " AND ".join(["", *(f"credentials[{i}].id = :d{i}" for i, _ in dropped)])
        ops: list[dict[str, Any]] = [
            self._delete_email(email, account.id),
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"ACCOUNT#{account.id}", "sk": "META"}),
                    "UpdateExpression": f"{update} SET epoch = :new, recovery = :new",
                    "ConditionExpression": f"email = :e AND size(credentials) = :n{ids} AND {same}",
                    "ExpressionAttributeValues": _item(
                        {
                            ":new": new_epoch,
                            ":e": email,
                            ":n": len(account.credentials),
                            **values,
                            **{f":d{i}": c.id for i, c in dropped},
                        }
                    ),
                }
            },
            *(
                {"Delete": {"TableName": self.table, "Key": _item({"pk": f"CRED#{c.id}", "sk": "META"})}}
                for c in removed
            ),
        ]
        self._transact(ops)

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

    def reset(self, link: ResetLink, password_hash: str, account: Account, epoch: str) -> None:
        """A reset proves the mailbox: the new password, `epoch` (fresh) as both the session epoch and the recovery
        generation (so the link works once), and the passkeys registered after this email was linked removed, together
        or not at all. The older ones stay: a thief who links his own email cannot reset the owner's passkeys away.
        Only while the account still holds the link's email at the link's recovery generation and the passkeys are the
        ones in `account`, each checked at its place. The session epoch is not checked: a password holder rotating it
        cannot kill the link. Only the dropped entries are removed, each by its place and id; the kept ones are not
        written back, so a sign count bumped after `account` was read stays. AccountConflict otherwise."""
        drop = [(i, c) for i, c in enumerate(account.credentials) if c.id not in account.email_keeps]
        removed = [c for _, c in drop]
        same, values = epoch_is(link.recovery, "recovery")
        drops = " REMOVE " + ", ".join(f"credentials[{i}]" for i, _ in drop) if drop else ""
        ids = " AND ".join(["", *(f"credentials[{i}].id = :d{i}" for i, _ in drop)])
        # The kept entries are checked too: a removal and an add landing between the read and this write keep the
        # count but swap a key in, and that key would be "kept".
        keep = [(i, c) for i, c in enumerate(account.credentials) if c.id in account.email_keeps]
        ids += " AND ".join(["", *(f"credentials[{i}].id = :k{i}" for i, _ in keep)])
        ops: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"EMAIL#{link.email}", "sk": "META"}),
                    "UpdateExpression": "SET passwordHash = :h",
                    "ExpressionAttributeValues": _item({":h": password_hash}),
                }
            },
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"ACCOUNT#{account.id}", "sk": "META"}),
                    "UpdateExpression": f"SET epoch = :e, recovery = :e{drops}",
                    "ConditionExpression": f"email = :mail AND size(credentials) = :n{ids} AND {same}",
                    "ExpressionAttributeValues": _item(
                        {
                            ":e": epoch,
                            ":mail": link.email,
                            ":n": len(account.credentials),
                            **values,
                            **{f":d{i}": c.id for i, c in drop},
                            **{f":k{i}": c.id for i, c in keep},
                        }
                    ),
                }
            },
            *(
                {"Delete": {"TableName": self.table, "Key": _item({"pk": f"CRED#{c.id}", "sk": "META"})}}
                for c in removed
            ),
        ]
        self._transact(ops)

    # ---- reset links: only the token's hash is stored; one hour, dead once `recovery` moves (any reset) ----
    def put_reset_link(self, token: str, email: str, account_id: str, recovery: str, now_s: int) -> None:
        row = {"pk": f"RESET#{sha256_hex(token)}", "sk": "META", "email": email, "accountId": account_id,
               "recovery": recovery, "ttl": now_s + RESET_LINK_TTL_S}  # fmt: skip
        self.db.put_item(TableName=self.table, Item=_item(row), ConditionExpression="attribute_not_exists(pk)")

    def reset_link(self, token: str, now_s: int) -> ResetLink | None:
        """The live link, left in place."""
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"RESET#{sha256_hex(token)}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r or int(_plain(r["Item"])["ttl"]) <= now_s:
            return None
        it = _plain(r["Item"])
        return ResetLink(str(it["email"]), str(it["accountId"]), str(it.get("recovery", "")))

    # ---- email links: only the token's hash is stored; one hour, one use ----
    def put_email_link(self, token: str, link: EmailLink, now_s: int) -> None:
        change = (
            {} if link.change is None else {"newEmail": link.change.email, "passwordHash": link.change.password_hash}
        )
        row = {"pk": f"EMAILCHG#{sha256_hex(token)}", "sk": "META", "accountId": link.account_id, "epoch": link.epoch,
               "email": link.email, **change, "ttl": now_s + RESET_LINK_TTL_S}  # fmt: skip
        self.db.put_item(TableName=self.table, Item=_item(row), ConditionExpression="attribute_not_exists(pk)")

    def take_email_link(self, token: str, now_s: int) -> EmailLink | None:
        """The live link, deleted in the same call: the second caller finds nothing."""
        try:
            r = self.db.delete_item(
                TableName=self.table,
                Key=_item({"pk": f"EMAILCHG#{sha256_hex(token)}", "sk": "META"}),
                ConditionExpression="#t > :now",
                ExpressionAttributeNames={"#t": "ttl"},
                ExpressionAttributeValues=_item({":now": now_s}),
                ReturnValues="ALL_OLD",
            )
        except ClientError as e:
            if _code(e) != CONDITION_FAILED:
                raise
            return None
        it = _plain(r["Attributes"])
        change = NewEmail(str(it["newEmail"]), str(it["passwordHash"])) if "newEmail" in it else None
        return EmailLink(str(it["accountId"]), str(it["epoch"]), str(it["email"]), change)

    # ---- pending registrations: one per register or /me/email, never blocking another ----
    def put_pending(self, email: str, pending_id: str, pending: Pending, code: str, now_s: int) -> None:
        match pending.claim:
            case NewAccount(name):
                whose: dict[str, Any] = {"displayName": name}
            case ExistingAccount(account_id, epoch, replaces):
                whose = {"accountId": account_id, "epoch": epoch, **({"replaces": replaces} if replaces else {})}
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
        replaces = it.get("replaces")
        claim: Claim = (
            ExistingAccount(str(it["accountId"]), str(it.get("epoch", "")), None if replaces is None else str(replaces))
            if "accountId" in it
            else NewAccount(str(it["displayName"]))
        )
        return Pending(str(it["passwordHash"]), claim)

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

    def clear(self, kind: str, key: str, window_s: int, now_s: int) -> None:
        """Forget the uses of the current window (a reset gives the owner back her account's link budget)."""
        start = now_s // window_s * window_s
        self.db.delete_item(TableName=self.table, Key=_item({"pk": f"RATE#{kind}#{key}", "sk": str(start)}))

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
