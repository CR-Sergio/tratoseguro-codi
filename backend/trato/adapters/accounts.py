"""Accounts on the deal table (same table, new key families; see docs/design/accounts.md).

pk                  sk                  what
ACCOUNT#<id>        META                displayName, createdAt, epoch, recovery?, credentials [{id, alg, publicKey,
                                        signCount, createdAt}], email?, emailAt?, emailKeeps? (held passkeys older
                                        than it)
                                        legalName?, phone? (unverified), payoutClabe? (whole: never leaves the backend
                                        but through trato.ops), privacyVersion?, privacyAt?
ACCOUNT#<id>        DEAL#<dealId>       role, title, amount, linkedAt, hiddenAt?, hiddenAtVersion?
CRED#<credentialId> META                accountId
CHALLENGE#<id>      META                kind, challenge, accountId, displayName, epoch, ttl (one use)
SESSION#<sha256>    META                accountId, epoch, ttl
ACCOUNT#<id>        SESSION#<sha256>    ttl (index: a password reset revokes every session of the account)
DEAL#<id>           META                accounts {accountId: party}, linked {party: accountId}
DEVICE#<sha256>     META                accountId, epoch, ttl (a phone that signed in with the password)

Session and device tokens are stored only as SHA-256. DynamoDB TTL deletes lazily, so every read also checks
`ttl`. A session, device, challenge or pending email whose `epoch` is not the account's is dead: a reset, a
removed passkey or a removed or changed email rotates it (docs/design/account-recovery.md). `recovery` is the
generation reset links are bound to: only a reset or a change or removal of the email rotates it, so nothing a
password holder does with passkeys or sign-ins kills a link in the owner's inbox. A missing `epoch` or `recovery`
reads as ""."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, cast

from botocore.exceptions import ClientError

from trato.adapters.store import _item, _plain
from trato.domain.model import Party

CHALLENGE_TTL_S = 5 * 60
SESSION_TTL_S = 30 * 24 * 3600
DEVICE_TTL_S = 180 * 24 * 3600

ChallengeKind = Literal["register", "device", "login"]


def sha256_hex(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Credential:
    id: str
    alg: int
    public_key: str
    sign_count: int
    created_at: int = 0


@dataclass(frozen=True, slots=True)
class Account:
    id: str
    display_name: str
    created_at: int
    credentials: tuple[Credential, ...]
    email: str | None = None
    epoch: str = ""
    email_at: int | None = None
    email_keeps: tuple[str, ...] = ()
    recovery: str = ""
    tour_at: int | None = None
    legal_name: str | None = None
    phone: str | None = None
    payout_clabe: str | None = field(default=None, repr=False)
    privacy_version: str | None = None
    privacy_at: int | None = None


@dataclass(frozen=True, slots=True)
class Session:
    account_id: str
    epoch: str = ""


@dataclass(frozen=True, slots=True)
class Challenge:
    challenge: str
    account_id: str
    display_name: str
    epoch: str = ""


@dataclass(frozen=True, slots=True)
class Linked:
    deal_id: str
    role: Party
    title: str
    amount: str
    linked_at: int
    hidden_at: int | None = None
    hidden_version: int | None = None


class AccountConflict(Exception):
    """Something this write needs to be unique already exists (a credential, or a deal's party)."""


def _code(e: ClientError) -> str:
    return str(e.response.get("Error", {}).get("Code", ""))


def epoch_is(epoch: str, path: str = "epoch") -> tuple[str, dict[str, Any]]:
    """A condition: the account's epoch is still `epoch` (rows written before epochs have none)."""
    if not epoch:
        return f"attribute_not_exists({path})", {}
    return f"{path} = :epoch", {":epoch": epoch}


def _profile_fields(it: dict[str, Any]) -> dict[str, Any]:
    def text(key: str) -> str | None:
        return None if it.get(key) is None else str(it[key])

    return {
        "legal_name": text("legalName"),
        "phone": text("phone"),
        "payout_clabe": text("payoutClabe"),
        "privacy_version": text("privacyVersion"),
        "privacy_at": None if it.get("privacyAt") is None else int(it["privacyAt"]),
    }


def _cred_item(c: Credential) -> dict[str, Any]:
    return {"id": c.id, "alg": c.alg, "publicKey": c.public_key, "signCount": c.sign_count, "createdAt": c.created_at}


class AccountStore:
    def __init__(self, table: str, client: Any) -> None:
        self.table, self.db = table, client

    # ---- accounts ----
    def get(self, account_id: str) -> Account | None:
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        creds = tuple(
            Credential(
                str(c["id"]), int(c["alg"]), str(c["publicKey"]), int(c["signCount"]), int(c.get("createdAt", 0))
            )
            for c in it["credentials"]
        )
        email, email_at = it.get("email"), it.get("emailAt")
        return Account(
            account_id,
            str(it["displayName"]),
            int(it["createdAt"]),
            creds,
            None if email is None else str(email),
            str(it.get("epoch", "")),
            None if email_at is None else int(email_at),
            tuple(str(i) for i in it.get("emailKeeps", [])),
            str(it.get("recovery", "")),
            None if it.get("tourAt") is None else int(it["tourAt"]),
            **_profile_fields(it),
        )

    def account_for_credential(self, credential_id: str) -> str | None:
        r = self.db.get_item(TableName=self.table, Key=_item({"pk": f"CRED#{credential_id}", "sk": "META"}))
        return str(_plain(r["Item"])["accountId"]) if "Item" in r else None

    def create(self, account_id: str, display_name: str, cred: Credential, now_ms: int) -> None:
        """Account and its first passkey, together or not at all. A credential id belongs to one account."""
        ops = [
            self._put({"pk": f"ACCOUNT#{account_id}", "sk": "META", "displayName": display_name,
                       "createdAt": now_ms, "credentials": [_cred_item(cred)]}),
            self._put({"pk": f"CRED#{cred.id}", "sk": "META", "accountId": account_id}),
        ]  # fmt: skip
        self._transact(ops)

    def add_credential(self, account_id: str, cred: Credential, epoch: str) -> None:
        """Only while the account's epoch is still `epoch`, the one the request's session was checked against: an
        add racing a reset loses. Never under an id `emailKeeps` still lists: the authenticator picks the id, so a
        new key under the id of a removed older one would count as older than the email. AccountConflict otherwise,
        or when the credential belongs to an account."""
        same, values = epoch_is(epoch)
        ops = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
                    "UpdateExpression": "SET credentials = list_append(credentials, :c)",
                    "ConditionExpression": f"attribute_exists(pk) AND {same} AND NOT contains(emailKeeps, :id)",
                    "ExpressionAttributeValues": _item({":c": [_cred_item(cred)], ":id": cred.id, **values}),
                }
            },
            self._put({"pk": f"CRED#{cred.id}", "sk": "META", "accountId": account_id}),
        ]
        self._transact(ops)

    def remove_credential(self, account: Account, credential_id: str, epoch: str) -> None:
        """Remove one passkey, and its id from `emailKeeps` in the same write, and rotate the epoch, so every session,
        device and pending work of the account dies with it. `emailKeeps` then names only keys that still exist.
        AccountConflict when the epoch moved since `account` was read (another removal won), or the id's place in
        `emailKeeps` is not the one read (a first email linked meanwhile)."""
        index = next(i for i, c in enumerate(account.credentials) if c.id == credential_id)
        same, values = epoch_is(account.epoch)
        if credential_id in account.email_keeps:
            k = account.email_keeps.index(credential_id)
            keeps_update, keeps_cond = f", emailKeeps[{k}]", f"emailKeeps[{k}] = :id"
        else:
            keeps_update, keeps_cond = "", "NOT contains(emailKeeps, :id)"
        ops = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"ACCOUNT#{account.id}", "sk": "META"}),
                    "UpdateExpression": f"REMOVE credentials[{index}]{keeps_update} SET epoch = :e",
                    "ConditionExpression": f"credentials[{index}].id = :id AND {keeps_cond} AND {same}",
                    "ExpressionAttributeValues": _item({":e": epoch, ":id": credential_id, **values}),
                }
            },
            {"Delete": {"TableName": self.table, "Key": _item({"pk": f"CRED#{credential_id}", "sk": "META"})}},
        ]
        self._transact(ops)

    def rename(self, account_id: str, display_name: str) -> None:
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
            UpdateExpression="SET displayName = :n",
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues=_item({":n": display_name}),
        )

    def finish_tour(self, account_id: str, now_ms: int) -> None:
        """The account chose never to see the tour again. The first time is kept; asking again changes nothing."""
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
            UpdateExpression="SET tourAt = if_not_exists(tourAt, :t)",
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues=_item({":t": now_ms}),
        )

    # ---- profile ----
    def set_profile(self, account_id: str, legal_name: str, phone: str | None, keep_phone: bool = False) -> None:
        """Legal name and phone (None removes it; `keep_phone` leaves the saved one alone). The phone is never
        verified, so nothing here treats it as proof."""
        names, values = {"#n": "legalName"}, {":n": legal_name}
        expression = "SET #n = :n"
        if phone:
            names["#p"] = "phone"
            values[":p"] = phone
            expression += ", #p = :p"
        elif not keep_phone:
            names["#p"] = "phone"
            expression += " REMOVE #p"
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
            UpdateExpression=expression,
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeNames=names,
            ExpressionAttributeValues=_item(values),
        )

    def set_payout(self, account_id: str, clabe: str | None, epoch: str) -> None:
        """Set or remove the payout CLABE, only while the account's epoch is still `epoch`, the one the request's
        session and proof were checked against: a change racing a reset loses. AccountConflict then."""
        same, values = epoch_is(epoch)
        if clabe is not None:
            values[":c"] = clabe
        try:
            self.db.update_item(
                TableName=self.table,
                Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
                UpdateExpression="SET payoutClabe = :c" if clabe is not None else "REMOVE payoutClabe",
                ConditionExpression=f"attribute_exists(pk) AND {same}",
                **({"ExpressionAttributeValues": _item(values)} if values else {}),
            )
        except ClientError as e:
            if _code(e) != "ConditionalCheckFailedException":
                raise
            raise AccountConflict("the account changed") from e

    def accept_privacy(self, account_id: str, version: str, now_ms: int) -> None:
        self.db.update_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
            UpdateExpression="SET privacyVersion = :v, privacyAt = :t",
            ConditionExpression="attribute_exists(pk)",
            ExpressionAttributeValues=_item({":v": version, ":t": now_ms}),
        )

    def bump_sign_count(self, account: Account, cred: Credential, new_count: int) -> bool:
        """Compare-and-set on the stored count, so two sign-ins racing on one passkey cannot both win."""
        if new_count == cred.sign_count:
            return True
        index = next(i for i, c in enumerate(account.credentials) if c.id == cred.id)
        try:
            self.db.update_item(
                TableName=self.table,
                Key=_item({"pk": f"ACCOUNT#{account.id}", "sk": "META"}),
                UpdateExpression=f"SET credentials[{index}].signCount = :new",
                ConditionExpression=f"credentials[{index}].id = :id AND credentials[{index}].signCount = :old",
                ExpressionAttributeValues=_item({":new": new_count, ":id": cred.id, ":old": cred.sign_count}),
            )
        except ClientError as e:
            if _code(e) != "ConditionalCheckFailedException":
                raise
            return False
        return True

    # ---- challenges: one use ----
    def put_challenge(
        self,
        challenge_id: str,
        kind: ChallengeKind,
        challenge_b64: str,
        account_id: str,
        name: str,
        now_s: int,
        epoch: str = "",
    ) -> None:
        """`epoch` is the one of the session that asked for it (adding a passkey); verify refuses it once it moved."""
        row = {
            "pk": f"CHALLENGE#{challenge_id}",
            "sk": "META",
            "kind": kind,
            "challenge": challenge_b64,
            "accountId": account_id,
            "displayName": name,
            "epoch": epoch,
            "ttl": now_s + CHALLENGE_TTL_S,
        }
        self.db.put_item(TableName=self.table, Item=_item(row), ConditionExpression="attribute_not_exists(pk)")

    def take_challenge(self, challenge_id: str, kind: ChallengeKind, now_s: int) -> Challenge | None:
        """Delete-and-read in one conditional call: the second caller finds nothing. Expired or wrong kind: None."""
        try:
            r = self.db.delete_item(
                TableName=self.table,
                Key=_item({"pk": f"CHALLENGE#{challenge_id}", "sk": "META"}),
                ConditionExpression="#k = :kind AND #t > :now",
                ExpressionAttributeNames={"#k": "kind", "#t": "ttl"},
                ExpressionAttributeValues=_item({":kind": kind, ":now": now_s}),
                ReturnValues="ALL_OLD",
            )
        except ClientError as e:
            if _code(e) != "ConditionalCheckFailedException":
                raise
            return None
        it = _plain(r["Attributes"])
        return Challenge(str(it["challenge"]), str(it["accountId"]), str(it["displayName"]), str(it.get("epoch", "")))

    # ---- sessions ----
    def put_session(
        self, token: str, account_id: str, now_s: int, epoch: str = "", checks: Sequence[dict[str, Any]] = ()
    ) -> None:
        """`epoch` is the account's as the sign-in read it before checking the proof. `checks` are extra
        conditions of the same transaction (the password still being the one checked). AccountConflict if any
        fails."""
        digest, ttl = sha256_hex(token), now_s + SESSION_TTL_S
        row = {"pk": f"SESSION#{digest}", "sk": "META", "accountId": account_id, "epoch": epoch, "ttl": ttl}
        self._transact(
            [self._put(row), self._put({"pk": f"ACCOUNT#{account_id}", "sk": f"SESSION#{digest}", "ttl": ttl}), *checks]
        )

    def session_account(self, token: str, now_s: int) -> str | None:
        found = self.session(token, now_s)
        return None if found is None else found.account_id

    def session(self, token: str, now_s: int) -> Session | None:
        """A live session: not expired, still indexed, and of the account's current epoch."""
        if not token:
            return None
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"SESSION#{sha256_hex(token)}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        if int(it["ttl"]) <= now_s:
            return None
        account_id, digest = str(it["accountId"]), sha256_hex(token)
        indexed = self.db.get_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": f"SESSION#{digest}"}),
            ConsistentRead=True,
        )
        if "Item" not in indexed:
            return None  # no index row: a reset could not reach it, so refuse
        epoch = str(it.get("epoch", ""))
        if epoch != self._epoch(account_id):
            return None  # signed in before a reset or a passkey removal
        return Session(account_id, epoch)

    def _epoch(self, account_id: str) -> str | None:
        r = self.db.get_item(
            TableName=self.table,
            Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": "META"}),
            ConsistentRead=True,
            ProjectionExpression="#e, pk",
            ExpressionAttributeNames={"#e": "epoch"},
        )
        return None if "Item" not in r else str(_plain(r["Item"]).get("epoch", ""))

    # ---- devices: a phone that signed in with the password gets its own login limit ----
    def put_device(self, token: str, account_id: str, epoch: str, now_s: int) -> None:
        row = {"pk": f"DEVICE#{sha256_hex(token)}", "sk": "META", "accountId": account_id, "epoch": epoch,
               "ttl": now_s + DEVICE_TTL_S}  # fmt: skip
        self.db.put_item(TableName=self.table, Item=_item(row))

    def device(self, token: str, now_s: int) -> tuple[str, str] | None:
        """(accountId, epoch) of a live device token, or None."""
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"DEVICE#{sha256_hex(token)}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        return None if int(it["ttl"]) <= now_s else (str(it["accountId"]), str(it.get("epoch", "")))

    def end_session(self, token: str) -> None:
        gone = self.db.delete_item(
            TableName=self.table,
            Key=_item({"pk": f"SESSION#{sha256_hex(token)}", "sk": "META"}),
            ReturnValues="ALL_OLD",
        )
        if "Attributes" in gone:
            account_id = str(_plain(gone["Attributes"])["accountId"])
            self.db.delete_item(
                TableName=self.table, Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": f"SESSION#{sha256_hex(token)}"})
            )

    def end_all_sessions(self, account_id: str) -> None:
        """Every session of the account, through the index rows. Paged, so a long history is still emptied."""
        start: dict[str, Any] | None = None
        while True:
            page = self.db.query(
                TableName=self.table,
                KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
                ExpressionAttributeValues=_item({":pk": f"ACCOUNT#{account_id}", ":p": "SESSION#"}),
                ConsistentRead=True,
                **({"ExclusiveStartKey": start} if start else {}),
            )
            for row in map(_plain, page["Items"]):
                self.db.delete_item(TableName=self.table, Key=_item({"pk": str(row["sk"]), "sk": "META"}))
                self.db.delete_item(TableName=self.table, Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": row["sk"]}))
            start = page.get("LastEvaluatedKey")
            if not start:
                return

    # ---- deals of an account ----
    def link(self, account_id: str, deal_id: str, role: Party, title: str, amount: str, now_ms: int) -> None:
        """Tie a deal's party to an account, once. AccountConflict if the party or the account is already linked.
        Deals written before accounts existed have no `accounts`/`linked` maps; they are created first."""
        try:
            self.db.update_item(
                TableName=self.table,
                Key=_item({"pk": f"DEAL#{deal_id}", "sk": "META"}),
                UpdateExpression="SET accounts = if_not_exists(accounts, :e), linked = if_not_exists(linked, :e)",
                ConditionExpression="attribute_exists(pk)",
                ExpressionAttributeValues=_item({":e": {}}),
            )
        except ClientError as e:
            if _code(e) != "ConditionalCheckFailedException":
                raise
            raise AccountConflict("deal does not exist") from e
        ops = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": f"DEAL#{deal_id}", "sk": "META"}),
                    "UpdateExpression": "SET accounts.#a = :role, linked.#r = :a",
                    "ConditionExpression": "attribute_exists(pk) AND attribute_not_exists(linked.#r)"
                    " AND attribute_not_exists(accounts.#a)",
                    "ExpressionAttributeNames": {"#a": account_id, "#r": role},
                    "ExpressionAttributeValues": _item({":role": role, ":a": account_id}),
                }
            },
            self._put(
                {"pk": f"ACCOUNT#{account_id}", "sk": f"DEAL#{deal_id}", "role": role, "title": title,
                 "amount": amount, "linkedAt": now_ms}
            ),
        ]  # fmt: skip
        self._transact(ops)

    def linked_deals(self, account_id: str) -> list[Linked]:
        r = self.db.query(
            TableName=self.table,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
            ExpressionAttributeValues=_item({":pk": f"ACCOUNT#{account_id}", ":p": "DEAL#"}),
            ConsistentRead=True,
        )
        out = [
            Linked(
                str(i["sk"]).removeprefix("DEAL#"),
                cast(Party, i["role"]),
                str(i["title"]),
                str(i["amount"]),
                int(i["linkedAt"]),
                int(i["hiddenAt"]) if "hiddenAt" in i else None,
                int(i["hiddenAtVersion"]) if "hiddenAtVersion" in i else None,
            )
            for i in map(_plain, r["Items"])
        ]
        return sorted(out, key=lambda x: x.linked_at, reverse=True)

    def hide(self, account_id: str, deal_id: str, version: int, now_ms: int) -> bool:
        """Mark one linked deal hidden for this account at the deal's `version`. Only this account's row changes.
        False when the account is not linked to the deal."""
        return self._set_hidden(
            account_id, deal_id, "SET hiddenAt = :t, hiddenAtVersion = :v", {":t": now_ms, ":v": version}
        )

    def unhide(self, account_id: str, deal_id: str) -> bool:
        return self._set_hidden(account_id, deal_id, "REMOVE hiddenAt, hiddenAtVersion", {})

    def _set_hidden(self, account_id: str, deal_id: str, expression: str, values: dict[str, Any]) -> bool:
        try:
            self.db.update_item(
                TableName=self.table,
                Key=_item({"pk": f"ACCOUNT#{account_id}", "sk": f"DEAL#{deal_id}"}),
                UpdateExpression=expression,
                ConditionExpression="attribute_exists(pk)",
                **({"ExpressionAttributeValues": _item(values)} if values else {}),
            )
        except ClientError as e:
            if _code(e) != "ConditionalCheckFailedException":
                raise
            return False
        return True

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
