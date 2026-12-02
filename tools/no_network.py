"""pytest plugin, loaded for every run by `-p no_network` in pyproject.toml: no test opens a
network connection to AWS, pey or anything else.

moto and the fakes in backend/trato/adapters/fakes.py run in-process, and the CDK template tests talk
to jsii over pipes, so a test that reaches for a socket is calling a real service by mistake.
"""

import socket

import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **_kwargs: object) -> None:
        raise RuntimeError(
            f"tests may not use the network (tried {args[1:] or args!r}). "
            "Use FakePey/FakeScheduler from trato.adapters.fakes or moto's mock_aws instead."
        )

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)
