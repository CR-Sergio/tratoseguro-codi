"""DynamoDB single table. One transition = one TransactWriteItems:
META (conditional on version) + EVENT + LEDGER entries + OUTBOX effects + indexes + dedupe keys.
All of it is written, or none of it.

pk                  sk                         what
DEAL#<id>           META                       deal json, version, party token hashes, buyer invite hash
DEAL#<id>           EVENT#<ver>                event log (replayable)
DEAL#<id>           LEDGER#<ver>#<n>           balanced ledger transaction, append-only
DEAL#<id>           OUTBOX#<ver>#<n>           side effect; DynamoDB Streams -> outbox Lambda
CHARGE#<qrId>       CHARGE                     pey QR -> deal (webhook lookup), QR image
DEDUP#<key>         DEDUP                      webhook-id / pey transactionId already applied (ttl)
UNMATCHED#<id>      UNMATCHED                  verified payment we could not apply (ops review)
DEAL#<id>           CASE#<ver>#<n>             one dispute entry, put only if absent (statement, photos, by, at)
DISPUTES            <openedAt:013d>#<dealId>   index of disputes, put only if absent
DEAL#<id>           SIG#<party>                who signed: name, checkbox, template, version, ip, user agent
"""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any, cast

import boto3
from boto3.dynamodb.types import TypeDeserializer, TypeSerializer
from botocore.exceptions import ClientError

from trato.codec import decode, encode
from trato.domain.ledger import LedgerTx
from trato.domain.model import (
    Changed,
    Deal,
    FileEvidence,
    IndexCharge,
    IndexDispute,
    LedgerPost,
    Notify,
    OutboxEffect,
    Party,
    RecordSignature,
    RequestCodiCharge,
    RequestPayout,
    ScheduleTimer,
)

DEDUP_TTL_S = 30 * 24 * 3600
_ser, _de = TypeSerializer(), TypeDeserializer()


class VersionConflict(Exception):
    pass


class Duplicate(Exception):
    pass


def _item(d: dict[str, Any]) -> dict[str, Any]:
    return {k: _ser.serialize(v) for k, v in d.items()}


def _plain(item: dict[str, Any]) -> dict[str, Any]:
    return {k: _de.deserialize(v) for k, v in item.items()}


def _deal_json(deal: Deal) -> str:
    return json.dumps(encode(replace(deal, version=0)))


def _signature_row(pk: str, effect: RecordSignature) -> dict[str, Any]:
    e = effect.evidence
    return {
        "pk": pk,
        "sk": f"SIG#{effect.party}",
        "party": effect.party,
        "termsHash": effect.terms_hash,
        "template": effect.template,
        "version": effect.version,
        "agreed": e.agreed,
        "name": e.name,
        "ip": e.ip,
        "userAgent": e.user_agent,
        "accountId": e.account_id,
        "at": effect.at,
    }


class DealStore:
    def __init__(self, table: str, client: Any = None) -> None:
        self.table = table
        self.db: Any = client or boto3.client("dynamodb")

    # ---- reads ----
    def load(self, deal_id: str) -> tuple[Deal, dict[str, Party]] | None:
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"DEAL#{deal_id}", "sk": "META"}), ConsistentRead=True
        )
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        deal = cast(Deal, decode(json.loads(it["data"])))
        return replace(deal, version=int(it["version"])), cast(dict[str, Party], it["tokens"])

    def load_accounts(self, deal_id: str) -> dict[str, Party]:
        """accountId -> party for the accounts linked to this deal."""
        r = self.db.get_item(
            TableName=self.table, Key=_item({"pk": f"DEAL#{deal_id}", "sk": "META"}), ConsistentRead=True
        )
        return cast(dict[str, Party], _plain(r["Item"]).get("accounts", {})) if "Item" in r else {}

    def deal_for_charge(self, qr_id: str) -> tuple[str, str | None] | None:
        r = self.db.get_item(TableName=self.table, Key=_item({"pk": f"CHARGE#{qr_id}", "sk": "CHARGE"}))
        if "Item" not in r:
            return None
        it = _plain(r["Item"])
        return str(it["dealId"]), it.get("qrImage")

    def _query(self, deal_id: str, prefix: str) -> list[dict[str, Any]]:
        r = self.db.query(
            TableName=self.table,
            KeyConditionExpression="pk = :pk AND begins_with(sk, :p)",
            ExpressionAttributeValues=_item({":pk": f"DEAL#{deal_id}", ":p": prefix}),
            ConsistentRead=True,
        )
        return [_plain(i) for i in r["Items"]]

    def ledger(self, deal_id: str) -> list[LedgerTx]:
        return [cast(LedgerTx, decode(json.loads(i["data"]))) for i in self._query(deal_id, "LEDGER#")]

    def events(self, deal_id: str) -> list[str]:
        return [str(i["event"]) for i in self._query(deal_id, "EVENT#")]

    def event_log(self, deal_id: str) -> list[tuple[str, str, int]]:
        """(event, actor, epoch ms) in commit order: when each step really happened."""
        return [(str(i["event"]), str(i["actor"]), int(i["at"])) for i in self._query(deal_id, "EVENT#")]

    def case_file(self, deal_id: str) -> list[dict[str, Any]]:
        """Every dispute entry in filing order: by, statement, photos, at."""
        return [
            {"by": str(i["by"]), "statement": str(i["statement"]), "photos": tuple(i["photos"]), "at": int(i["at"])}
            for i in self._query(deal_id, "CASE#")
        ]

    def signatures(self, deal_id: str) -> dict[Party, dict[str, Any]]:
        """Each party's signing evidence, by party. The ip, user agent and account id are for trato.ops only."""
        return {cast(Party, str(i["party"])): i for i in self._query(deal_id, "SIG#")}

    def disputes(self) -> list[str]:
        """Deal ids of every dispute ever opened, newest first."""
        r = self.db.query(
            TableName=self.table,
            KeyConditionExpression="pk = :pk",
            ExpressionAttributeValues=_item({":pk": "DISPUTES"}),
            ScanIndexForward=False,
            ConsistentRead=True,
        )
        return [str(_plain(i)["dealId"]) for i in r["Items"]]

    def outbox_items(self, deal_id: str) -> list[dict[str, Any]]:
        return self._query(deal_id, "OUTBOX#")

    # ---- writes ----
    def create(self, deal: Deal, seller_token_hash: str, invite_hash: str) -> None:
        """The table keeps only SHA-256 hashes. The buyer has no token until the invite is redeemed."""
        row = {"pk": f"DEAL#{deal.id}", "sk": "META", "version": 0, "data": _deal_json(deal)}
        tokens: dict[str, Party] = {seller_token_hash: "SELLER"}
        self.db.put_item(
            TableName=self.table,
            Item=_item({**row, "tokens": tokens, "invite": invite_hash, "accounts": {}, "linked": {}}),
            ConditionExpression="attribute_not_exists(pk)",
        )

    def redeem_invite(self, deal_id: str, invite_hash: str, buyer_token_hash: str) -> bool:
        """Swap the one-time invite for the buyer's token, atomically. False if it is wrong or already used."""
        try:
            self.db.update_item(
                TableName=self.table,
                Key=_item({"pk": f"DEAL#{deal_id}", "sk": "META"}),
                UpdateExpression="SET #t.#b = :buyer REMOVE #i",
                ConditionExpression="#i = :invite",
                ExpressionAttributeNames={"#t": "tokens", "#b": buyer_token_hash, "#i": "invite"},
                ExpressionAttributeValues=_item({":buyer": "BUYER", ":invite": invite_hash}),
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
            return False
        return True

    def commit(
        self, before: Deal, changed: Changed, input_name: str, actor: str, now_ms: int, dedupe: tuple[str, ...]
    ) -> Deal:
        after = replace(before, state=changed.next, version=before.version + 1)
        pk, ver = f"DEAL#{before.id}", f"{after.version:010d}"
        ops: list[dict[str, Any]] = [
            {
                "Update": {
                    "TableName": self.table,
                    "Key": _item({"pk": pk, "sk": "META"}),
                    "UpdateExpression": "SET #d = :d, #v = :nv",
                    "ConditionExpression": "#v = :v",
                    "ExpressionAttributeNames": {"#d": "data", "#v": "version"},
                    "ExpressionAttributeValues": _item(
                        {":d": _deal_json(after), ":nv": after.version, ":v": before.version}
                    ),
                }
            },
            self._put(
                {
                    "pk": pk,
                    "sk": f"EVENT#{ver}",
                    "event": changed.event,
                    "input": input_name,
                    "actor": actor,
                    "at": now_ms,
                }
            ),
        ]
        for n, effect in enumerate(changed.effects):
            match effect:
                case LedgerPost():
                    ops.append(
                        self._put({"pk": pk, "sk": f"LEDGER#{ver}#{n:03d}", "data": json.dumps(encode(effect.tx))})
                    )
                case IndexCharge():
                    row: dict[str, Any] = {"pk": f"CHARGE#{effect.qr_id}", "sk": "CHARGE", "dealId": before.id}
                    if effect.qr_image is not None:
                        row["qrImage"] = effect.qr_image
                    ops.append(self._put(row))
                case FileEvidence():
                    ops.append(
                        self._put(
                            {
                                "pk": pk,
                                "sk": f"CASE#{ver}#{n:03d}",
                                "by": effect.by,
                                "statement": effect.statement,
                                "photos": list(effect.photos),
                                "at": effect.at,
                            }
                        )
                    )
                case IndexDispute():
                    ops.append(
                        self._put({"pk": "DISPUTES", "sk": f"{effect.opened_at:013d}#{before.id}", "dealId": before.id})
                    )
                case RecordSignature():
                    ops.append(self._put(_signature_row(pk, effect)))
                case RequestCodiCharge() | ScheduleTimer() | RequestPayout() | Notify():
                    ops.append(self._outbox(pk, f"OUTBOX#{ver}#{n:03d}", before.id, effect))
        first_dedupe = len(ops)
        for key in dedupe:
            ops.append(self._put({"pk": f"DEDUP#{key}", "sk": "DEDUP", "ttl": now_ms // 1000 + DEDUP_TTL_S}))
        try:
            self.db.transact_write_items(TransactItems=ops)
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "TransactionCanceledException":
                raise
            reasons = [r.get("Code") for r in e.response.get("CancellationReasons", [])]
            if any(code == "ConditionalCheckFailed" for code in reasons[first_dedupe:]):
                raise Duplicate(",".join(dedupe)) from e
            raise VersionConflict(before.id) from e
        return after

    def _put(self, row: dict[str, Any]) -> dict[str, Any]:
        return {"Put": {"TableName": self.table, "Item": _item(row), "ConditionExpression": "attribute_not_exists(pk)"}}

    def _outbox(self, pk: str, sk: str, deal_id: str, effect: OutboxEffect) -> dict[str, Any]:
        return self._put({"pk": pk, "sk": sk, "dealId": deal_id, "effect": json.dumps(encode(effect))})

    def record_unmatched(self, key: str, reason: str, payload: str) -> None:
        try:
            self.db.put_item(
                TableName=self.table,
                Item=_item({"pk": f"UNMATCHED#{key}", "sk": "UNMATCHED", "reason": reason, "payload": payload}),
                ConditionExpression="attribute_not_exists(pk)",
            )
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") != "ConditionalCheckFailedException":
                raise
