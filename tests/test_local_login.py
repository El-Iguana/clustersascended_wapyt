"""Local sign-in, and CA_REQUIRE_LOGIN=false (no sign-in on the local network)."""
from __future__ import annotations

import asyncio

import pytest

from services import config, local_login


@pytest.fixture
def mode(monkeypatch):
    def set_mode(*, require_login: bool, local_login_on: bool = True, loopback: bool = False) -> str:
        monkeypatch.setattr(config, "REQUIRE_LOGIN", require_login)
        monkeypatch.setattr(config, "LOCAL_LOGIN", local_login_on)
        return local_login.load(loopback)

    yield set_mode
    local_login._state.update(enabled=False, lan=False)


def _login_get(client: str, query: bytes = b"") -> tuple[list, bool]:
    """Run the middleware on GET /clusters_ascended/login; return (sent, passed_through)."""
    sent, passed = [], []

    async def app(scope, receive, send):
        passed.append(True)

    async def send(message):
        sent.append(message)

    scope = {"type": "http", "method": "GET", "path": "/clusters_ascended/login",
             "query_string": query, "client": (client, 50000),
             "headers": [(b"sec-fetch-mode", b"navigate")]}
    asyncio.run(local_login.LocalLoginRedirect(app)(scope, None, send))
    return sent, bool(passed)


def test_default_https_deployment_has_no_auto_sign_in(mode):
    assert "not a loopback" in mode(require_login=True)
    assert not local_login.enabled()
    assert not local_login.is_local_peer("192.168.1.50")


def test_loopback_deployment_signs_in_this_machine_only(mode):
    mode(require_login=True, loopback=True)
    assert local_login.enabled() and not local_login.lan_mode()
    assert local_login.is_local_peer("127.0.0.1")
    assert not local_login.is_local_peer("192.168.1.50")


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "192.168.1.50", "10.0.0.7",
                                  "172.16.4.2", "169.254.1.1", "fd00::5"])
def test_no_login_mode_signs_in_the_local_network(mode, host):
    assert "OFF" in mode(require_login=False)          # in an HTTPS (non-loopback) deployment
    assert local_login.lan_mode()
    assert local_login.is_local_peer(host)


@pytest.mark.parametrize("host", ["8.8.8.8", "2001:4860::8888", "", "testclient"])
def test_no_login_mode_still_asks_everyone_else(mode, host):
    mode(require_login=False)
    assert not local_login.is_local_peer(host)


def test_no_login_mode_wins_over_local_login_off(mode):
    mode(require_login=False, local_login_on=False)
    assert local_login.lan_mode()


def test_login_page_redirects_lan_browsers_even_after_sign_out(mode):
    mode(require_login=False)
    for query in (b"", b"manual=1"):
        sent, passed = _login_get("192.168.1.50", query)
        assert not passed
        assert sent[0]["status"] == 303
        assert dict(sent[0]["headers"])[b"location"] == local_login.LOCAL_PATH.encode()


def test_login_page_shows_the_form_to_outsiders(mode):
    mode(require_login=False)
    sent, passed = _login_get("8.8.8.8")
    assert passed and not sent


def test_login_page_manual_form_still_works_in_loopback_mode(mode):
    mode(require_login=True, loopback=True)
    _sent, passed = _login_get("127.0.0.1", b"manual=1")
    assert passed
