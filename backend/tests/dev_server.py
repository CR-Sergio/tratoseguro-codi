"""Local server for working on `web/` without AWS or pey: the real API handler on moto DynamoDB and
FakePey, the outbox drained after every request, and `POST /dev/pay/<dealId>` to pay the CoDi QR the
way a bank app would. Run `pnpm dev`, then open http://localhost:8787 (passkeys refuse IP addresses, so not 127.0.0.1).
A phone on the same Wi-Fi (HOST=0.0.0.0) is plain http: invite links work,
passkeys do not. One minute stands in for one hour of the deal's windows (DEMO_HOUR_MS).
MAX_AMOUNT_MXN=100 lowers the per-deal cap, DEMO=1 shows the demo notice and CONTACT_EMAIL=<address> names the
privacy contact, as on the deployed app."""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit

import boto3
from boto3.dynamodb.types import TypeSerializer
from moto import mock_aws

from trato.adapters.aws import SimulatedPayout
from trato.adapters.fakes import FakeMailer, FakePey, FakePhotoStore, FakeScheduler
from trato.adapters.store import DealStore
from trato.config import PRIVACY_VERSION, key_fingerprint, parse_contact_email, parse_max_amount
from trato.domain.model import AwaitingFunds
from trato.domain.money import parse_mxn, to_decimal_string
from trato.handlers import api, outbox, pey_webhook, wiring
from trato.handlers.wiring import Deps, default_policy
from trato.ports import Mail

WEB = Path(__file__).resolve().parents[2] / "web"
PORT = int(os.environ.get("PORT", "8787"))
HOST = os.environ.get("HOST", "127.0.0.1")  # 0.0.0.0 opens it to the LAN, for a real phone
DEMO = os.environ.get("DEMO", "").strip().lower() in ("true", "1", "yes")
SECRET = "whsec_" + base64.b64encode(b"dev-server-secret-dev-server-32b").decode()


class Dev:
    def __init__(self) -> None:
        db = boto3.client("dynamodb", region_name="us-east-1")
        db.create_table(
            TableName="dev",
            KeySchema=[{"AttributeName": "pk", "KeyType": "HASH"}, {"AttributeName": "sk", "KeyType": "RANGE"}],
            AttributeDefinitions=[
                {"AttributeName": "pk", "AttributeType": "S"},
                {"AttributeName": "sk", "AttributeType": "S"},
            ],
            BillingMode="PAY_PER_REQUEST",
        )
        self.store = DealStore("dev", db)
        self.pey = FakePey(SECRET)
        self.mailer = FakeMailer(on_send=self.show_mail)
        self.photos = FakePhotoStore()
        now = lambda: int(time.time() * 1000)  # noqa: E731
        hour_ms = int(os.environ.get("DEMO_HOUR_MS", "60000"))
        self.max_amount = parse_max_amount(os.environ.get("MAX_AMOUNT_MXN"))
        policy = default_policy(hour_ms, self.max_amount)
        wiring.use(
            Deps(
                self.store,
                self.pey,
                SimulatedPayout(),
                FakeScheduler(now),
                SECRET,
                policy,
                now,
                web_origin=f"http://localhost:{PORT}",
                mailer=self.mailer,
                photos=self.photos,
            )
        )
        self.seen: set[tuple[str, str]] = set()  # outbox sk repeats across deals; pk makes it unique

    @staticmethod
    def show_mail(mail: Mail) -> None:
        sys.stderr.write(f"MAIL to {mail.to}: code {mail.code}\n")

    def drain(self, deal_id: str) -> None:
        """Stands in for DynamoDB Streams: feed unseen OUTBOX# items to the outbox Lambda."""
        while fresh := [i for i in self.store.outbox_items(deal_id) if (i["pk"], i["sk"]) not in self.seen]:
            for item in fresh:
                self.seen.add((item["pk"], item["sk"]))
                image = {k: TypeSerializer().serialize(v) for k, v in item.items()}
                outbox.handler({"Records": [{"dynamodb": {"NewImage": image, "SequenceNumber": "1"}}]})

    def pay_stale(self, deal_id: str, amount: str | None = None) -> tuple[int, dict[str, Any]]:
        """Pays the last QR made for the deal whatever its state: a bank app still holding the QR after a cancel."""
        qrs = [f"qr{i + 1:08d}" for i, meta in enumerate(self.pey.created) if meta.get("dealId") == deal_id]
        if not qrs:
            return 409, {"error": "no QR was ever made for this deal"}
        headers, body = self.pey.pay(qrs[-1], int(time.time()), None if amount is None else parse_mxn(amount))
        r = pey_webhook.handler({"headers": headers, "body": body.decode(), "isBase64Encoded": False})
        self.drain(deal_id)
        return r["statusCode"], json.loads(r["body"])

    @staticmethod
    def make_mediator(session: str) -> tuple[int, dict[str, Any]]:
        """Dev only: the signed-in account joins the mediator list with its current passkeys pinned, as
        `-c mediators=<accountId>:<fingerprint>` does on a deploy."""
        deps = wiring.get()
        found = deps.accounts.session(session, deps.now_ms() // 1000)
        account = None if found is None else deps.accounts.get(found.account_id)
        if account is None:
            return 401, {"error": "sign in first"}
        deps.mediators = {
            **deps.mediators,
            account.id: frozenset(key_fingerprint(c.public_key) for c in account.credentials),
        }
        return 200, {"mediator": True}

    def pay(self, deal_id: str) -> tuple[int, dict[str, Any]]:
        loaded = self.store.load(deal_id)
        if loaded is None or not isinstance(loaded[0].state, AwaitingFunds) or loaded[0].state.charge is None:
            return 409, {"error": "no CoDi charge to pay on this deal"}
        headers, body = self.pey.pay(loaded[0].state.charge.qr_id, int(time.time()))
        r = pey_webhook.handler({"headers": headers, "body": body.decode(), "isBase64Encoded": False})
        self.drain(deal_id)
        return r["statusCode"], json.loads(r["body"])


def vars_of(mail: Mail) -> dict[str, str]:
    return {"to": mail.to, "subject": mail.subject, "code": mail.code, "body": mail.body}


def api_event(method: str, target: str, headers: dict[str, str], body: str, ip: str) -> dict[str, Any]:
    """The event API Gateway's HTTP API sends: the path in rawPath and the query string apart."""
    url = urlsplit(target)
    event: dict[str, Any] = {
        "requestContext": {"http": {"method": method, "sourceIp": ip}},
        "rawPath": url.path,
        "headers": {k.lower(): v for k, v in headers.items()},
        "body": body,
    }
    if url.query:
        event["queryStringParameters"] = dict(parse_qsl(url.query))
    return event


class Handler(BaseHTTPRequestHandler):
    dev: Dev

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("content-type", content_type)
        self.send_header("cache-control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, body: dict[str, Any]) -> None:
        self._send(status, json.dumps(body).encode(), "application/json")

    def _api(self, method: str) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        event = api_event(method, self.path, dict(self.headers.items()), body, self.client_address[0])
        r = api.handler(event)
        path = event["rawPath"]
        deal_id = path.split("/")[2] if path.startswith("/deals/") else ""
        deal_id = str(json.loads(r["body"]).get("dealId", deal_id))
        if deal_id:
            self.dev.drain(deal_id)
        self._send(r["statusCode"], r["body"].encode(), "application/json")

    def do_GET(self) -> None:
        if self.path.startswith(("/deals/", "/me", "/mediation/")):
            return self._api("GET")
        if self.path.startswith("/dev/photos/"):
            photo = self.dev.photos.sealed.get(self.path.removeprefix("/dev/photos/"))
            local = self.client_address[0] in ("127.0.0.1", "::1")
            if photo is None or not local:
                return self._json(404, {"error": "not found"})
            return self._send(200, photo, "image/jpeg")
        if self.path == "/dev/mail":
            return self._json(200, {"mail": [vars_of(m) for m in self.dev.mailer.sent[-10:]]})
        if self.path == "/config.json":
            cap = to_decimal_string(self.dev.max_amount)
            disputes = bool(wiring.get().mediators)
            contact = parse_contact_email(os.environ.get("CONTACT_EMAIL"))
            return self._json(
                200,
                {
                    "apiUrl": "",
                    "dev": True,
                    "demo": DEMO,
                    "disputes": disputes,
                    "maxAmount": cap,
                    "privacyVersion": PRIVACY_VERSION,
                    **({"contactEmail": contact} if contact else {}),
                },
            )
        rel = self.path.split("?")[0].split("#")[0].lstrip("/") or "index.html"
        target = (WEB / rel).resolve()
        if WEB not in target.parents or not target.is_file():
            return self._json(404, {"error": "not found"})
        self._send(200, target.read_bytes(), mimetypes.guess_type(target.name)[0] or "application/octet-stream")

    def do_POST(self) -> None:
        if self.path.startswith("/dev/paylate/"):
            target = urlsplit(self.path)
            amount = dict(parse_qsl(target.query)).get("amount")
            status, body = self.dev.pay_stale(target.path.removeprefix("/dev/paylate/"), amount)
            return self._json(status, body)
        if self.path == "/dev/mediator":
            status, body = self.dev.make_mediator(self.headers.get("x-trato-session", ""))
            return self._json(status, body)
        if self.path.startswith("/dev/pay/"):
            status, body = self.dev.pay(self.path.removeprefix("/dev/pay/"))
            return self._json(status, body)
        if self.path.startswith(("/deals", "/auth/", "/me", "/photos", "/mediation/")):
            return self._api("POST")
        return self._json(404, {"error": "no such route"})

    def do_PATCH(self) -> None:
        self._write("PATCH")

    def do_PUT(self) -> None:
        self._write("PUT")

    def do_DELETE(self) -> None:
        self._write("DELETE")

    def _write(self, method: str) -> None:
        if self.path.startswith(("/deals", "/auth/", "/me", "/photos", "/mediation/")):
            return self._api(method)
        return self._json(404, {"error": "no such route"})

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"{self.command} {self.path} -> {args[1] if len(args) > 1 else ''}\n")


def main() -> None:
    os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
    with mock_aws():
        Handler.dev = Dev()
        sys.stderr.write(f"TratoSeguro dev server on {HOST}:{PORT}. Open http://localhost:{PORT} (not 127.0.0.1)\n")
        HTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
