"""The unit tier's guard really blocks the network, so "unit tests are offline" is enforced, not assumed."""

from __future__ import annotations

import socket

import pytest


def test_opening_a_network_connection_in_a_unit_test_fails_loudly():
    with pytest.raises(RuntimeError, match="move this test to tests/integration"):
        socket.create_connection(("127.0.0.1", 5432), timeout=1)
