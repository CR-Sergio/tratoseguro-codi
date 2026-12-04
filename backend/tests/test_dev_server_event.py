"""The dev server must hand the API the same event shape API Gateway does, or a route that works in AWS
fails locally (GET /me/deals?hidden=1 answered "no such route")."""

from dev_server import api_event


def test_the_query_string_is_not_part_of_the_path() -> None:
    event = api_event("GET", "/me/deals?hidden=1", {"X-Trato-Session": "s"}, "", "127.0.0.1")
    assert event["rawPath"] == "/me/deals"
    assert event["queryStringParameters"] == {"hidden": "1"}
    assert event["headers"] == {"x-trato-session": "s"}
    assert event["requestContext"]["http"] == {"method": "GET", "sourceIp": "127.0.0.1"}


def test_a_path_without_a_query_has_no_query_parameters() -> None:
    assert "queryStringParameters" not in api_event("POST", "/deals", {}, "{}", "127.0.0.1")
