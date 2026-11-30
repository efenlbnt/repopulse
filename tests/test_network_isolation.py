"""Guard test: real network access must be blocked during the test run."""

import socket

import pytest
from pytest_socket import SocketBlockedError


def test_network_access_is_blocked() -> None:
    # pytest-socket also emits a UserWarning when a test touches a socket.
    with pytest.raises(SocketBlockedError), pytest.warns(UserWarning, match="socket"):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)
