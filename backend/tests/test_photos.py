"""F-17: photos of the item, sealed into the signed terms. Through `handler` on moto with the fake store."""

import base64
import hashlib
import json
from typing import Any

from conftest import Env

from trato.domain.model import Deal, Draft, Terms
from trato.domain.money import parse_mxn
from trato.domain.transition import terms_hash
from trato.handlers import api, wiring

JPEG = b"\xff\xd8\xff\xe0" + b"photo-bytes"


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def jpeg(n: int) -> bytes:
    return JPEG + bytes([n]) * n


def upload(data: bytes, ip: str = "1.2.3.4", extra: dict[str, Any] | None = None) -> dict[str, Any]:
    event = {
        "requestContext": {"http": {"method": "POST", "sourceIp": ip}},
        "rawPath": "/photos",
        "headers": {},
        "body": json.dumps({"data": b64(data), **(extra or {})}),
    }
    r = api.handler(event)
    return {**json.loads(r["body"]), "http": r["statusCode"]}


def create(env: Env, photos: list[str] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"title": "Bici", "amount": "100.00"}
    if photos is not None:
        body["photos"] = photos
    return env.call("POST", "/deals", body)


def test_upload_then_create_seals_the_photos_for_both_parties(env: Env) -> None:
    shas = [upload(jpeg(i))["sha256"] for i in (1, 2)]
    made = create(env, shas)
    assert made["http"] == 201 and [p["sha256"] for p in made["photos"]] == shas
    joined = env.call("POST", f"/deals/{made['dealId']}/join", {"invite": made["invite"]})
    for token in (made["sellerToken"], joined["buyerToken"]):
        seen = env.call("GET", f"/deals/{made['dealId']}", token=token)
        assert [p["sha256"] for p in seen["photos"]] == shas
        assert all(p["url"] for p in seen["photos"])
    assert set(shas) <= set(wiring.get().photos.sealed)  # type: ignore[attr-defined]


def test_a_viewer_with_no_token_or_session_gets_no_urls(env: Env) -> None:
    made = create(env, [upload(jpeg(1))["sha256"]])
    seen = env.call("GET", f"/deals/{made['dealId']}")
    assert seen["http"] == 200 and "photos" not in seen
    assert "/dev/photos" not in json.dumps(seen)
    other = create(env)
    assert env.call("GET", f"/deals/{made['dealId']}", token=other["sellerToken"]).get("photos") is None


def test_terms_hash_changes_with_the_photos_and_not_without_them() -> None:
    def h(photos: tuple[str, ...]) -> str:
        t = Terms("Bici", parse_mxn("100.00"), "IN_PERSON_QR", photos)
        return terms_hash(Deal("d" * 32, 0, 0, t, wiring.default_policy(), Draft()))

    a, b = "a" * 64, "b" * 64
    assert len({h((a,)), h((b,)), h((a, b)), h((b, a)), h(())}) == 5
    legacy = json.dumps(
        {"deal": "d" * 32, "title": "Bici", "amount": 10000, "delivery": "IN_PERSON_QR"}, sort_keys=True
    )
    assert h(()) == hashlib.sha256(legacy.encode()).hexdigest()


def test_the_deal_hash_covers_the_photos(env: Env) -> None:
    sha = upload(jpeg(1))["sha256"]
    with_photo, without = create(env, [sha]), create(env)
    assert with_photo["termsHash"] != without["termsHash"]


def test_refused_uploads(env: Env) -> None:
    assert upload(b"\x89PNG\r\n\x1a\n....")["error"] == "PHOTO_INVALID"
    assert upload(b"")["error"] == "PHOTO_INVALID"
    big = upload(JPEG + b"0" * 1_500_000)
    assert big["http"] == 413 and big["error"] == "PHOTO_TOO_BIG"
    r = api.handler(
        {
            "requestContext": {"http": {"method": "POST", "sourceIp": "9.9.9.9"}},
            "rawPath": "/photos",
            "headers": {},
            "body": json.dumps({"data": "not base64 !!"}),
        }
    )
    assert json.loads(r["body"])["error"] == "PHOTO_INVALID"
    assert not wiring.get().photos.pending  # type: ignore[attr-defined]


def test_refused_photo_lists(env: Env) -> None:
    unknown = create(env, [hashlib.sha256(b"never uploaded").hexdigest()])
    assert unknown["http"] == 400 and unknown["error"] == "PHOTO_UNKNOWN"
    seven = [upload(jpeg(i))["sha256"] for i in range(1, 8)]
    assert create(env, seven)["error"] == "PHOTO_INVALID"
    assert create(env, seven[:6])["http"] == 201
    one = seven[0]
    assert create(env, [one, one])["error"] == "PHOTO_INVALID"
    assert create(env, ["../etc/passwd"])["error"] == "PHOTO_INVALID"


def test_one_unknown_photo_seals_nothing(env: Env) -> None:
    good = upload(jpeg(1))["sha256"]
    create(env, [good, "f" * 64])
    assert not wiring.get().photos.sealed  # type: ignore[attr-defined]


def test_the_servers_hash_wins_over_the_clients(env: Env) -> None:
    data = jpeg(3)
    got = upload(data, extra={"sha256": "0" * 64})
    assert got["sha256"] == hashlib.sha256(data).hexdigest()


def test_upload_limit_per_ip(env: Env) -> None:
    for i in range(30):
        assert upload(jpeg(i % 200), ip="5.5.5.5")["http"] == 201
    assert upload(jpeg(1), ip="5.5.5.5")["http"] == 429
    assert upload(jpeg(1), ip="6.6.6.6")["http"] == 201
