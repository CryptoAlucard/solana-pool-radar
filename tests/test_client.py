from pathlib import Path

import httpx
import pytest

from radar.client import ApiError, OnchainClient, Pace
from radar.config import from_env, Settings


def _settings(**overrides):
    data = dict(
        mode="keyless",
        base_url="https://api.geckoterminal.com/api/v2",
        api_key_header=None,
        api_key=None,
        db_path=Path("data/radar.db"),
        host="127.0.0.1",
        port=8741,
        solana_rpc_url=None,
    )
    data.update(overrides)
    return Settings(**data)


def _client(handler, **overrides):
    return OnchainClient(
        _settings(**overrides),
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        clock=lambda: 0,
        min_interval=0,
        per_minute=1000,
    )


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def test_pace_keeps_a_minimum_gap_and_a_per_minute_cap():
    clock = _Clock()
    pace = Pace(10, 2, clock.sleep, clock)
    pace.wait()
    pace.wait()
    assert clock.t == pytest.approx(2)
    capped = _Clock()
    pace = Pace(2, 0, capped.sleep, capped)
    pace.wait()
    pace.wait()
    pace.wait()
    assert capped.t >= 60


def test_keyless_new_pools_has_no_api_key_and_pro_calls_are_not_sent():
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"data": []})

    client = _client(handler)
    assert client.new_pools(1) == {"data": []}
    assert client.megafilter_newest() is None
    assert client.top_holders("Mint") is None
    assert client.holders_chart("Mint") is None
    assert len(seen) == 1
    request = seen[0]
    assert request.url.host == "api.geckoterminal.com"
    assert request.url.path == "/api/v2/networks/solana/new_pools"
    assert "version=20230203" in request.headers["Accept"]
    assert "x-cg-pro-api-key" not in request.headers
    assert "x-cg-demo-api-key" not in request.headers


def test_pro_megafilter_sends_the_pro_header_and_hides_the_key_from_errors(monkeypatch):
    monkeypatch.setenv("COINGECKO_API_KEY", "secret-test-key")
    monkeypatch.setenv("COINGECKO_DEMO_API_KEY", "demo-also-set")
    monkeypatch.setenv("SOLANA_RPC_URL", "off")
    settings = from_env()
    assert settings.mode == "pro"
    assert settings.ignored_demo is True
    assert "secret-test-key" not in repr(settings)
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        if request.url.path.endswith("/pools/megafilter"):
            return httpx.Response(200, json={"data": []})
        return httpx.Response(503, json={"error": "secret-test-key should not leak"})

    client = OnchainClient(
        settings,
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        clock=lambda: 0,
        min_interval=0,
        per_minute=1000,
    )
    assert client.megafilter_newest() == {"data": []}
    assert seen[0].headers["x-cg-pro-api-key"] == "secret-test-key"
    assert seen[0].url.host == "pro-api.coingecko.com"
    assert "networks=solana" in str(seen[0].url)
    with pytest.raises(ApiError) as caught:
        client.new_pools(1)
    assert "secret-test-key" not in str(caught.value)
    assert caught.value.status == 503


def test_demo_mode_and_empty_keys(monkeypatch):
    monkeypatch.setenv("COINGECKO_API_KEY", "")
    monkeypatch.setenv("COINGECKO_DEMO_API_KEY", "")
    monkeypatch.setenv("SOLANA_RPC_URL", "off")
    assert from_env().mode == "keyless"
    monkeypatch.setenv("COINGECKO_DEMO_API_KEY", "demo-key")
    settings = from_env()
    assert settings.mode == "demo"
    assert settings.base_url == "https://api.coingecko.com/api/v3/onchain"
    seen = []

    def handler(request: httpx.Request):
        seen.append(request)
        return httpx.Response(200, json={"data": []})

    client = OnchainClient(
        settings,
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        clock=lambda: 0,
        min_interval=0,
        per_minute=1000,
    )
    client.new_pools(1)
    assert client.megafilter_newest() is None
    assert seen[0].headers["x-cg-demo-api-key"] == "demo-key"
    assert len(seen) == 1


def test_429_retries_once_and_waits_at_least_twenty_seconds():
    calls = {"n": 0}
    sleeps = []

    def limited(_request: httpx.Request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"data": []})

    client = OnchainClient(
        _settings(),
        transport=httpx.MockTransport(limited),
        sleep=lambda seconds: sleeps.append(seconds),
        clock=lambda: 0,
        min_interval=0,
        per_minute=1000,
    )
    assert client.trending_pools() == {"data": []}
    assert calls["n"] == 2
    assert sleeps[0] >= 20

    def always(_request: httpx.Request):
        calls["n"] += 1
        return httpx.Response(429, headers={"Retry-After": "0"})

    calls["n"] = 0
    client = OnchainClient(
        _settings(),
        transport=httpx.MockTransport(always),
        sleep=lambda seconds: sleeps.append(seconds),
        clock=lambda: 0,
        min_interval=0,
        per_minute=1000,
    )
    with pytest.raises(ApiError) as caught:
        client.new_pools(1)
    assert caught.value.status == 429
    assert calls["n"] == 2


def test_retries_429_and_does_not_follow_redirects():
    calls = {"n": 0}

    def limited(request: httpx.Request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"})
        return httpx.Response(200, json={"data": [{"ok": True}]})

    client = _client(limited)
    assert client.trending_pools()["data"][0]["ok"] is True
    assert calls["n"] == 2

    def redirect(_request: httpx.Request):
        calls["n"] += 1
        return httpx.Response(302, headers={"Location": "https://evil.example/steal"})

    calls["n"] = 0
    client = _client(redirect)
    with pytest.raises(ApiError) as caught:
        client.token_info("Mint")
    assert caught.value.status == 302
    assert calls["n"] == 1


def test_pace_caps_single_sleep_and_clears_after_machine_pause():
    from radar.client import Pace

    mono = {"t": 1000.0}
    wall = {"t": 5000.0}
    sleeps = []

    def clock():
        return mono["t"]

    def sleep(seconds):
        sleeps.append(seconds)
        mono["t"] += seconds
        wall["t"] += seconds

    pace = Pace(2, 0.0, sleep, clock)
    pace.wall = lambda: wall["t"]
    pace.wait()
    pace.wait()
    # Machine paused for an hour: wall clock advanced, monotonic clock did not.
    wall["t"] += 3600
    pace.wait()
    assert all(s <= 60 for s in sleeps)
    assert pace.stamps[-1] == mono["t"]
