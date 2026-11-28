"""Unit-test guard: unit tests run in-process and never touch a database or the network.

Integration tests (tests/integration) are the place for those. Making any socket connection here fail loudly
turns that rule from a convention into a check, so a unit test that accidentally reaches Postgres or Google
fails on the spot instead of quietly depending on a running service.
"""

from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True)
def forbid_network_connections(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise RuntimeError("unit tests must not open network connections; move this test to tests/integration")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
