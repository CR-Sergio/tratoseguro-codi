import socket
import urllib.request

import pytest


def test_a_test_cannot_open_a_connection() -> None:
    with pytest.raises(RuntimeError, match="may not use the network"):
        urllib.request.urlopen("https://api.pey.mx/", timeout=1)
    with pytest.raises(RuntimeError, match="may not use the network"):
        socket.create_connection(("127.0.0.1", 9))
