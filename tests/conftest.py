import pytest

from http_recorder import _serve, _stop


@pytest.fixture()
def server():
    httpd, thread = _serve()
    try:
        yield httpd
    finally:
        _stop(httpd, thread)
