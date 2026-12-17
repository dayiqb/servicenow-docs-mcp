"""Hosted mode: one server over Streamable HTTP for many users (snow_docs_mcp.hosted).

The guard (client address, rate limit, headers) is driven as plain ASGI through httpx; the
whole app is served by a real uvicorn on a free local port and driven by the SDK's own
client, as a custom connector would drive it.
"""

from __future__ import annotations

import socket
import threading
import time

import anyio
import httpx
import pytest
import uvicorn
from conftest import fake_models_on_disk, install_index, make_entry
from mcp import Client

from snow_docs_mcp import config, hosted, models, server, setup

# --- which transport ---------------------------------------------------------------------


def test_stdio_is_the_default(monkeypatch) -> None:
    monkeypatch.delenv("SNOW_DOCS_TRANSPORT", raising=False)
    assert config.hosted() is False


@pytest.mark.parametrize("value", ["http", "HTTP", " streamable-http "])
def test_http_is_switched_on_by_the_environment(monkeypatch, value) -> None:
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", value)
    assert config.hosted() is True


def test_main_serves_http_with_the_flag(monkeypatch) -> None:
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "stdio")  # main() switches it; restored after
    seen = {}
    monkeypatch.setattr(hosted, "serve", lambda settings: seen.setdefault("s", settings))
    server.main(["--http", "--host", "0.0.0.0", "--port", "9123"])
    assert config.hosted() is True
    assert (seen["s"].host, seen["s"].port) == ("0.0.0.0", 9123)


def test_main_serves_http_from_the_environment(monkeypatch) -> None:
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "http")
    monkeypatch.setenv("SNOW_DOCS_PORT", "8111")
    seen = {}
    monkeypatch.setattr(hosted, "serve", lambda settings: seen.setdefault("s", settings))
    server.main([])
    assert seen["s"].port == 8111


def test_an_unknown_transport_is_refused(monkeypatch) -> None:
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "websocket")
    monkeypatch.setattr(hosted, "serve", lambda settings: pytest.fail("must not serve"))
    with pytest.raises(SystemExit) as stop:
        server.main([])
    assert stop.value.code == 2


# --- settings ----------------------------------------------------------------------------


def test_settings_defaults() -> None:
    s = hosted.Settings.from_env({})
    assert (s.host, s.port) == ("127.0.0.1", 8000)
    assert s.rate_per_minute == 120  # claude.ai users share Anthropic's few addresses
    assert s.trusted_proxies == ()
    assert s.max_body_bytes == 1024 * 1024
    assert s.allowed_hosts == ()


def test_settings_from_the_environment() -> None:
    s = hosted.Settings.from_env(
        {
            "SNOW_DOCS_HOST": "0.0.0.0",
            "SNOW_DOCS_PORT": "9000",
            "SNOW_DOCS_RATE_LIMIT": "30",
            "SNOW_DOCS_TRUSTED_PROXIES": "127.0.0.1, 10.0.0.0/8",
            "SNOW_DOCS_MAX_BODY_BYTES": "2048",
            "SNOW_DOCS_ALLOWED_HOSTS": "docs.example.com, docs.example.com:*",
        }
    )
    assert (s.host, s.port, s.rate_per_minute, s.max_body_bytes) == ("0.0.0.0", 9000, 30, 2048)
    assert [str(n) for n in s.trusted_proxies] == ["127.0.0.1/32", "10.0.0.0/8"]
    assert s.allowed_hosts == ("docs.example.com", "docs.example.com:*")


@pytest.mark.parametrize(
    "env",
    [
        {"SNOW_DOCS_PORT": "eighty"},
        {"SNOW_DOCS_RATE_LIMIT": "0"},
        {"SNOW_DOCS_MAX_BODY_BYTES": "-1"},
        {"SNOW_DOCS_TRUSTED_PROXIES": "not-an-address"},
    ],
)
def test_bad_settings_are_refused_with_the_variable_named(env) -> None:
    with pytest.raises(ValueError, match=next(iter(env))):
        hosted.Settings.from_env(env)


# --- who is asking -----------------------------------------------------------------------


def _scope(peer: str, xff: str | None = None) -> dict:
    headers = [(b"host", b"x")]
    if xff is not None:
        headers.append((b"x-forwarded-for", xff.encode()))
    return {"type": "http", "client": (peer, 5000), "headers": headers}


def test_forwarded_for_is_ignored_from_an_untrusted_peer() -> None:
    trusted = hosted.parse_networks("127.0.0.1")
    assert hosted.client_ip(_scope("203.0.113.9", "1.2.3.4"), trusted) == "203.0.113.9"


def test_forwarded_for_is_used_from_a_trusted_proxy() -> None:
    trusted = hosted.parse_networks("127.0.0.1")
    # a client can put anything first; the address the proxy added is the last one
    scope = _scope("127.0.0.1", "6.6.6.6, 198.51.100.7")
    assert hosted.client_ip(scope, trusted) == "198.51.100.7"


def test_forwarded_for_skips_every_trusted_hop() -> None:
    trusted = hosted.parse_networks("127.0.0.1,10.0.0.0/8")
    scope = _scope("127.0.0.1", "198.51.100.7, 10.1.2.3")
    assert hosted.client_ip(scope, trusted) == "198.51.100.7"


def test_a_trusted_proxy_without_forwarded_for_is_the_client() -> None:
    trusted = hosted.parse_networks("127.0.0.1")
    assert hosted.client_ip(_scope("127.0.0.1"), trusted) == "127.0.0.1"


def test_garbage_in_forwarded_for_falls_back_to_the_peer() -> None:
    trusted = hosted.parse_networks("127.0.0.1")
    assert hosted.client_ip(_scope("127.0.0.1", "nonsense"), trusted) == "127.0.0.1"


# --- rate limit --------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_rate_limit_allows_the_rate_then_refuses() -> None:
    clock = Clock()
    limit = hosted.RateLimiter(per_minute=3, clock=clock)
    assert [limit.allow("a")[0] for _ in range(3)] == [True, True, True]
    ok, retry_after = limit.allow("a")
    assert ok is False and 1 <= retry_after <= 60
    assert limit.allow("b")[0] is True  # per client


def test_rate_limit_refills_over_the_minute() -> None:
    clock = Clock()
    limit = hosted.RateLimiter(per_minute=60, clock=clock)
    for _ in range(60):
        limit.allow("a")
    assert limit.allow("a")[0] is False
    clock.now += 1.0  # one request's worth
    assert limit.allow("a")[0] is True
    assert limit.allow("a")[0] is False


def test_rate_limit_forgets_quiet_clients() -> None:
    clock = Clock()
    limit = hosted.RateLimiter(per_minute=10, clock=clock)
    for n in range(500):
        limit.allow(f"10.0.{n // 256}.{n % 256}")
    clock.now += 120
    limit.allow("late")
    assert len(limit) <= 1


# --- the guard, as plain ASGI ------------------------------------------------------------


def _echo_app():
    """An app that answers with the headers it was given."""
    seen = {}

    async def app(scope, receive, send):
        seen["headers"] = dict(scope["headers"])
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    return app, seen


def _get(app, path: str, peer: str = "203.0.113.9", headers: dict | None = None):
    async def go():
        transport = httpx.ASGITransport(app=app, client=(peer, 5000))
        async with httpx.AsyncClient(transport=transport, base_url="http://x") as c:
            return await c.get(path, headers=headers or {})

    return anyio.run(go)


def test_guard_answers_429_past_the_rate() -> None:
    inner, _ = _echo_app()
    app = hosted.Guard(inner, hosted.Settings.from_env({"SNOW_DOCS_RATE_LIMIT": "2"}))
    assert [_get(app, "/mcp").status_code for _ in range(2)] == [200, 200]
    refused = _get(app, "/mcp")
    assert refused.status_code == 429
    assert int(refused.headers["retry-after"]) >= 1
    assert _get(app, "/mcp", peer="198.51.100.1").status_code == 200


def test_guard_does_not_count_the_health_check() -> None:
    inner, _ = _echo_app()
    app = hosted.Guard(inner, hosted.Settings.from_env({"SNOW_DOCS_RATE_LIMIT": "1"}))
    for _ in range(5):
        assert _get(app, "/health").status_code == 200
    assert _get(app, "/mcp").status_code == 200


def test_guard_limits_the_forwarded_client_behind_the_proxy() -> None:
    inner, _ = _echo_app()
    env = {"SNOW_DOCS_RATE_LIMIT": "1", "SNOW_DOCS_TRUSTED_PROXIES": "127.0.0.1"}
    app = hosted.Guard(inner, hosted.Settings.from_env(env))
    one = {"x-forwarded-for": "198.51.100.1"}
    two = {"x-forwarded-for": "198.51.100.2"}
    assert _get(app, "/mcp", peer="127.0.0.1", headers=one).status_code == 200
    assert _get(app, "/mcp", peer="127.0.0.1", headers=two).status_code == 200
    assert _get(app, "/mcp", peer="127.0.0.1", headers=one).status_code == 429


def test_guard_drops_credentials_before_the_app_sees_them() -> None:
    inner, seen = _echo_app()
    app = hosted.Guard(inner, hosted.Settings.from_env({}))
    _get(app, "/mcp", headers={"authorization": "Bearer s3cret", "cookie": "a=b", "x-ok": "1"})
    assert b"authorization" not in seen["headers"] and b"cookie" not in seen["headers"]
    assert seen["headers"][b"x-ok"] == b"1"


# --- hosted behaviour of the tools -------------------------------------------------------


def test_newer_version_is_not_told_in_hosted_mode(monkeypatch) -> None:
    monkeypatch.setattr(setup, "newer_version", lambda: "99.0.0")
    monkeypatch.delenv("SNOW_DOCS_TRANSPORT", raising=False)
    assert "99.0.0" in server._newer_version_note()
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "http")
    assert server._newer_version_note() == ""
    monkeypatch.setattr(server, "_newer_version_told", False)
    assert server._newer_version_once() == ""


def test_sdk_tools_say_they_read_no_computer_in_hosted_mode(monkeypatch) -> None:
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "http")
    from snow_docs_mcp import sdk

    monkeypatch.setattr(sdk, "status", lambda: pytest.fail("must not look at this machine"))
    monkeypatch.setattr(sdk, "installed", lambda: pytest.fail("must not run now-sdk"))
    for result in (server.snow_docs_sdk_status(), server.snow_docs_sdk_explain("table-api")):
        assert result.ok is False
        assert "hosted" in result.message and "your own computer" in result.message


def test_hosted_instructions_name_no_local_tool() -> None:
    rules = server.answer_rules(hosted=True)
    assert "snow_docs_sdk" not in rules and "this computer" not in rules
    assert "Release setting" not in rules and "server's default release" in rules
    assert server.answer_rules(hosted=False) == server.ANSWER_RULES
    assert len(rules) <= 4096  # Claude Code cuts server instructions there


def test_status_shows_no_server_folder_in_hosted_mode(monkeypatch) -> None:
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(setup, "request", lambda release: None)
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "http")
    assert server.snow_docs_status().data_folder == ""


# --- one rerank at a time, with a bounded wait --------------------------------------------


class _SlowReranker:
    def __init__(self, release: threading.Event) -> None:
        self.release = release

    def rerank(self, query, docs, batch_size):
        self.release.wait(5)
        return [0.0 for _ in docs]


def test_a_rerank_waits_at_most_the_set_time(monkeypatch) -> None:
    gate = threading.Event()
    monkeypatch.setattr(models, "_get_reranker", lambda: _SlowReranker(gate))
    monkeypatch.setattr(models, "RERANK_WAIT_SECONDS", 0.2)
    first = threading.Thread(target=models.rerank, args=("q", ["a"]))
    first.start()
    time.sleep(0.05)
    started = time.monotonic()
    with pytest.raises(models.Busy):
        models.rerank("q", ["b"])
    assert time.monotonic() - started < 2
    gate.set()
    first.join()
    assert models.rerank("q", ["c"]) == [0.0]  # the lock was given back


def test_a_full_rerank_queue_refuses_at_once(monkeypatch) -> None:
    gate = threading.Event()
    monkeypatch.setattr(models, "_get_reranker", lambda: _SlowReranker(gate))
    monkeypatch.setattr(models, "RERANK_WAIT_SECONDS", 5.0)
    monkeypatch.setattr(models, "RERANK_MAX_WAITING", 1)
    running = threading.Thread(target=models.rerank, args=("q", ["a"]))
    waiting = threading.Thread(target=models.rerank, args=("q", ["b"]))
    running.start()
    time.sleep(0.05)
    waiting.start()
    time.sleep(0.05)
    started = time.monotonic()
    with pytest.raises(models.Busy):
        models.rerank("q", ["c"])
    assert time.monotonic() - started < 0.5
    gate.set()
    running.join()
    waiting.join()


def test_stdio_waits_for_the_reranker_as_long_as_it_takes() -> None:
    assert models.RERANK_WAIT_SECONDS is None and models.RERANK_MAX_WAITING is None


def test_hosted_settings_bound_the_rerank_wait(monkeypatch) -> None:
    monkeypatch.setattr(models, "RERANK_WAIT_SECONDS", None)
    monkeypatch.setattr(models, "RERANK_MAX_WAITING", None)
    hosted.apply(hosted.Settings.from_env({}))
    assert models.RERANK_WAIT_SECONDS == 30.0 and models.RERANK_MAX_WAITING == 16


# --- the whole app, over real HTTP -------------------------------------------------------


@pytest.fixture
def ready(monkeypatch, fixture_db, fake_models):
    """australia installed + models on disk; nothing downloads."""
    monkeypatch.setattr(setup, "start", lambda: None)
    monkeypatch.setattr(config, "BUILTIN_ENTRIES", {"australia": make_entry()})
    monkeypatch.delenv("SNOW_DOCS_INDEX_URL", raising=False)
    install_index(fixture_db, config.BUILTIN_ENTRIES["australia"])
    fake_models_on_disk()
    return fake_models


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(ready, monkeypatch):
    """The hosted app on a real local port; yields its base URL."""
    monkeypatch.setenv("SNOW_DOCS_TRANSPORT", "http")
    monkeypatch.setattr(models, "RERANK_WAIT_SECONDS", None)
    monkeypatch.setattr(models, "RERANK_MAX_WAITING", None)
    port = _free_port()
    settings = hosted.Settings.from_env(
        {
            "SNOW_DOCS_PORT": str(port),
            "SNOW_DOCS_RATE_LIMIT": "1000",
            "SNOW_DOCS_MAX_BODY_BYTES": "4096",
        }
    )
    instructions = server.mcp._lowlevel_server.instructions
    tools = dict(server.mcp._tool_manager._tools)
    app = hosted.build_app(settings)
    srv = uvicorn.Server(hosted.uvicorn_config(app, settings))
    thread = threading.Thread(target=srv.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not srv.started and time.monotonic() < deadline:
        time.sleep(0.02)
    assert srv.started
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        srv.should_exit = True
        thread.join(10)
        server.mcp._lowlevel_server.instructions = instructions
        server.mcp._tool_manager._tools.clear()
        server.mcp._tool_manager._tools.update(tools)


def test_health_answers_without_mcp(served) -> None:
    r = httpx.get(f"{served}/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["version"] == config.VERSION
    assert body["ready"] is True and body["release"] == "australia"


def test_a_search_over_http(served) -> None:
    async def go():
        async with Client(f"{served}/mcp") as client:
            names = {t.name for t in (await client.list_tools()).tools}
            result = await client.call_tool("snow_docs_search", {"query": "incident priority"})
            return names, client.instructions, result

    names, instructions, result = anyio.run(go)
    assert "snow_docs_search" in names
    assert not {"snow_docs_sdk_status", "snow_docs_sdk_explain"} & names
    assert "snow_docs_sdk" not in (instructions or "")
    assert result.is_error is False
    assert result.structured_content["ok"] is True and result.structured_content["hits"]


def test_an_oversized_body_is_refused(served) -> None:
    r = httpx.post(
        f"{served}/mcp",
        content=b"x" * 10_000,
        headers={
            "content-type": "application/json",
            "accept": "application/json, text/event-stream",
        },
    )
    assert r.status_code == 413


def test_a_foreign_host_header_is_refused_by_default(served) -> None:
    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "t", "version": "1"},
        },
    }
    headers = {"accept": "application/json, text/event-stream", "host": "evil.example"}
    r = httpx.post(f"{served}/mcp", json=initialize, headers=headers)
    assert r.status_code == 421


def test_requests_and_credentials_are_not_logged(served, caplog) -> None:
    caplog.set_level("DEBUG")
    secret = "Bearer s3cret-token"
    httpx.get(f"{served}/health", headers={"authorization": secret})
    httpx.post(f"{served}/mcp", content=b"{}", headers={"authorization": secret})
    assert not [r for r in caplog.records if r.name == "uvicorn.access"]
    assert "s3cret" not in caplog.text


def test_a_busy_reranker_is_a_clear_refusal(ready, monkeypatch) -> None:
    def busy(query, docs):
        raise models.Busy()

    monkeypatch.setattr(models, "rerank", busy)
    result = server.snow_docs_search("incident priority")
    # said as it is, not as "Search failed: ..." with a stack trace in the log for every one
    assert result.ok is False and result.message == str(models.Busy())


def test_warm_up_runs_one_search_once_the_docs_are_there(ready, monkeypatch) -> None:
    monkeypatch.setattr(hosted, "_warm", threading.Event())
    hosted._warm_up()
    assert hosted._warm.is_set() and ready.reranked_docs
    assert hosted._health_body()["warm"] is True


def test_warm_up_gives_up_when_the_docs_never_come(monkeypatch, fake_models) -> None:
    monkeypatch.setattr(hosted, "_warm", threading.Event())
    monkeypatch.setattr(setup, "search_ready", lambda release: False)
    hosted._warm_up(deadline_s=0.0)
    assert not hosted._warm.is_set()
