"""Hosted mode: one server for many users, over Streamable HTTP, as a custom connector.

    snow-docs-mcp --http [--host H] [--port P]     (or SNOW_DOCS_TRANSPORT=http)

The same tools as the stdio server, served at `/mcp` by the MCP SDK's own Streamable HTTP
transport, with these differences:

- Stateless: every request stands alone, so a restart (an update) breaks no session. A
  client on the 2026-07-28 protocol needs no session at all; an older one loses the server's
  back-channel, so the task card shows its fields open instead of asking in a form.
- Nothing that reads the computer it runs on: the SDK tools are left out, the status shows
  no folder, and there is no "a newer version is out" note (the host updates the server).
- One rerank at a time, as on a laptop, but a search waits at most RERANK_WAIT seconds and
  at most RERANK_MAX_WAITING searches wait at once; past either, it answers "busy" at once.
- Per-client rate limit (429 with Retry-After), a request-body limit (413), and the Host
  header checked against SNOW_DOCS_ALLOWED_HOSTS (421).
- No accounts and no credentials: Authorization, Proxy-Authorization and Cookie headers are
  dropped before anything reads them, and requests are not logged.
- `GET /health` answers {"status", "version", "release", "ready", "warm"} without MCP, and
  is not rate-limited.

Configuration (env vars; --host and --port override the first two):
    SNOW_DOCS_HOST              Address to bind. Default 127.0.0.1 (behind a proxy on the
                                same machine).
    SNOW_DOCS_PORT              Port. Default 8000.
    SNOW_DOCS_ALLOWED_HOSTS     Host header values to accept, comma-separated, e.g.
                                "docs.example.com". Empty: only localhost names when bound to
                                a loopback address; every name otherwise.
    SNOW_DOCS_RATE_LIMIT        Requests per minute per client address. Default 120. Users of
                                claude.ai, Desktop and mobile arrive from Anthropic's servers,
                                so they share a few addresses and this limit.
    SNOW_DOCS_TRUSTED_PROXIES   Addresses or networks whose X-Forwarded-For is believed,
                                comma-separated, e.g. "127.0.0.1". Default none: the client is
                                the address that connected.
    SNOW_DOCS_MAX_BODY_BYTES    Largest request body. Default 1048576 (1 MiB).
    SNOW_DOCS_RERANK_WAIT       Seconds a search waits for the reranker. Default 30.
    SNOW_DOCS_RERANK_MAX_WAITING
                                Searches that may wait for it at once. Default 16.
    SNOW_DOCS_MAX_CONNECTIONS   Open connections before new ones get 503. Default 100.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import math
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

logger = logging.getLogger(__name__)

Network = ipaddress.IPv4Network | ipaddress.IPv6Network

# Headers that carry credentials. The connector is authless: nothing downstream may read,
# use or log them, so they are gone before the app sees the request.
DROPPED_HEADERS = frozenset({b"authorization", b"proxy-authorization", b"cookie"})
HEALTH_PATH = "/health"
MCP_PATH = "/mcp"


def parse_networks(text: str) -> tuple[Network, ...]:
    """'127.0.0.1, 10.0.0.0/8' -> networks; ValueError for anything that is not one."""
    return tuple(
        ipaddress.ip_network(part.strip(), strict=False) for part in text.split(",") if part.strip()
    )


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_hosts: tuple[str, ...] = ()
    # Per address, and claude.ai, Claude Desktop and mobile reach a connector from Anthropic's
    # servers: their users share a few addresses. 120 is above what the reranker can answer
    # (about 25 searches a minute on 4 cores), so it stops one address hammering, not users.
    rate_per_minute: int = 120
    trusted_proxies: tuple[Network, ...] = ()
    max_body_bytes: int = 1024 * 1024
    rerank_wait_seconds: float = 30.0
    rerank_max_waiting: int = 16
    max_connections: int = 100

    @classmethod
    def from_env(cls, env: Mapping[str, str], argv: Sequence[str] = ()) -> Settings:
        """Settings from SNOW_DOCS_* variables and --host/--port; ValueError names the bad one."""
        values = dict(env)
        args = list(argv)
        while args:
            flag = args.pop(0)
            if flag not in ("--host", "--port") or not args:
                raise ValueError(f"unknown or incomplete argument {flag!r}; use --host H --port P")
            values["SNOW_DOCS_" + flag[2:].upper()] = args.pop(0)

        def number(name: str, default, kind=int, least=1):
            raw = (values.get(name) or "").strip()
            if not raw:
                return default
            try:
                value = kind(raw)
            except ValueError:
                raise ValueError(f"{name}={raw!r} is not a number") from None
            if value < least:
                raise ValueError(f"{name}={raw!r} must be at least {least}")
            return value

        try:
            proxies = parse_networks(values.get("SNOW_DOCS_TRUSTED_PROXIES", ""))
        except ValueError:
            raise ValueError(
                f"SNOW_DOCS_TRUSTED_PROXIES={values['SNOW_DOCS_TRUSTED_PROXIES']!r} is not a "
                "comma-separated list of addresses or networks"
            ) from None
        hosts = values.get("SNOW_DOCS_ALLOWED_HOSTS", "")
        return cls(
            host=(values.get("SNOW_DOCS_HOST") or "").strip() or cls.host,
            port=number("SNOW_DOCS_PORT", cls.port),
            allowed_hosts=tuple(h.strip() for h in hosts.split(",") if h.strip()),
            rate_per_minute=number("SNOW_DOCS_RATE_LIMIT", cls.rate_per_minute),
            trusted_proxies=proxies,
            max_body_bytes=number("SNOW_DOCS_MAX_BODY_BYTES", cls.max_body_bytes),
            rerank_wait_seconds=number(
                "SNOW_DOCS_RERANK_WAIT", cls.rerank_wait_seconds, float, least=0.1
            ),
            rerank_max_waiting=number("SNOW_DOCS_RERANK_MAX_WAITING", cls.rerank_max_waiting),
            max_connections=number("SNOW_DOCS_MAX_CONNECTIONS", cls.max_connections),
        )


# --- who is asking -----------------------------------------------------------------------


def _ip(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text.strip())
    except ValueError:
        return None


def _trusted(addr, networks: Iterable[Network]) -> bool:
    return addr is not None and any(addr in n for n in networks)


def client_ip(scope: Mapping, trusted: Sequence[Network]) -> str:
    """The address to count a request against.

    The connecting peer, unless it is a trusted proxy: then the right-most address in
    X-Forwarded-For that is not itself a trusted proxy. The left of that header is whatever
    the client wrote, so it is never believed on its own; anything unreadable falls back to
    the peer, which at worst counts the proxy's requests together.
    """
    peer = (scope.get("client") or ("",))[0] or ""
    if not trusted or not _trusted(_ip(peer), trusted):
        return peer
    forwarded = ",".join(
        v.decode("latin-1") for k, v in scope.get("headers", ()) if k == b"x-forwarded-for"
    )
    for hop in reversed([h for h in forwarded.split(",") if h.strip()]):
        addr = _ip(hop)
        if addr is None:
            return peer
        if not _trusted(addr, trusted):
            return str(addr)
    return peer


# --- rate limit --------------------------------------------------------------------------


class RateLimiter:
    """A token bucket per client: `per_minute` requests in a burst, refilled evenly.

    Used from the event loop only (one thread), so it takes no lock. Buckets of clients
    quiet for a minute are full again and are dropped, so memory follows active clients.
    """

    def __init__(self, per_minute: int, clock: Callable[[], float] = time.monotonic) -> None:
        self.capacity = float(per_minute)
        self.rate = per_minute / 60.0  # tokens per second
        self.clock = clock
        self._buckets: dict[str, tuple[float, float]] = {}  # key -> (tokens, at)
        self._pruned_at = clock()

    def __len__(self) -> int:
        return len(self._buckets)

    def allow(self, key: str) -> tuple[bool, int]:
        """(allowed, seconds until the next request would be)."""
        now = self.clock()
        if now - self._pruned_at >= 60.0:
            self._prune(now)
        tokens, at = self._buckets.get(key, (self.capacity, now))
        tokens = min(self.capacity, tokens + (now - at) * self.rate)
        if tokens >= 1.0:
            self._buckets[key] = (tokens - 1.0, now)
            return True, 0
        self._buckets[key] = (tokens, now)
        return False, max(1, math.ceil((1.0 - tokens) / self.rate))

    def _prune(self, now: float) -> None:
        full_after = self.capacity / self.rate
        self._buckets = {k: v for k, v in self._buckets.items() if now - v[1] < full_after}
        self._pruned_at = now


# --- the guard in front of the app -------------------------------------------------------


async def _send_json(send, status: int, body: dict, headers: Sequence[tuple[bytes, bytes]] = ()):
    data = json.dumps(body).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(data)).encode()),
                *headers,
            ],
        }
    )
    await send({"type": "http.response.body", "body": data})


class Guard:
    """ASGI middleware: drop credential headers, then rate-limit per client address.

    Plain ASGI rather than Starlette's BaseHTTPMiddleware, which would buffer the event
    streams Streamable HTTP answers with.
    """

    def __init__(self, app, settings: Settings) -> None:
        self.app = app
        self.settings = settings
        self.limiter = RateLimiter(settings.rate_per_minute)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = [(k, v) for k, v in scope["headers"] if k.lower() not in DROPPED_HEADERS]
        scope = {**scope, "headers": headers}
        if scope.get("path") != HEALTH_PATH:
            allowed, retry_after = self.limiter.allow(
                client_ip(scope, self.settings.trusted_proxies)
            )
            if not allowed:
                await _send_json(
                    send,
                    429,
                    {"error": f"Too many requests. Try again in {retry_after} seconds."},
                    [(b"retry-after", str(retry_after).encode())],
                )
                return
        await self.app(scope, receive, send)


# --- the app -----------------------------------------------------------------------------

_warm = threading.Event()


def apply(settings: Settings) -> None:
    """Bound how long and how many searches wait for the reranker."""
    from snow_docs_mcp import models

    models.RERANK_WAIT_SECONDS = settings.rerank_wait_seconds
    models.RERANK_MAX_WAITING = settings.rerank_max_waiting


def _health_body() -> dict:
    from snow_docs_mcp import config, setup

    release = config.default_release()
    return {
        "status": "ok",
        "version": config.VERSION,
        "release": release,
        "ready": setup.search_ready(release),
        "warm": _warm.is_set(),
    }


async def _health(_request):
    from starlette.responses import JSONResponse

    return JSONResponse(_health_body(), headers={"cache-control": "no-store"})


def _transport_security(settings: Settings):
    from mcp.server.transport_security import TransportSecuritySettings

    if not settings.allowed_hosts:
        return None  # the SDK's default: localhost names only, when bound to loopback
    names = [h for h in settings.allowed_hosts if not h.endswith(":*")]
    return TransportSecuritySettings(
        allowed_hosts=list(settings.allowed_hosts),
        # Only browsers send Origin; claude.ai connects from its servers and sends none.
        allowed_origins=[f"https://{h}" for h in names],
    )


def build_app(settings: Settings):
    """The ASGI app: the MCP SDK's Streamable HTTP app with /health, behind the Guard."""
    from starlette.routing import Route

    from snow_docs_mcp import server

    apply(settings)
    server.use_hosted_surface()
    app = server.mcp.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        max_request_body_size=settings.max_body_bytes,
        transport_security=_transport_security(settings),
        host=settings.host,
    )
    app.router.routes.append(Route(HEALTH_PATH, _health, methods=["GET"]))
    return Guard(app, settings)


def uvicorn_config(app, settings: Settings):
    import uvicorn

    # access_log=False only empties the logger's handlers; a handler added later (a test
    # harness, a logging setup) would bring request lines back. Off, whatever is attached.
    logging.getLogger("uvicorn.access").disabled = True
    return uvicorn.Config(
        app,
        host=settings.host,
        port=settings.port,
        # Requests are not logged: no addresses, no paths, nothing a client sent.
        access_log=False,
        # X-Forwarded-For is read by the Guard, from trusted proxies only.
        proxy_headers=False,
        server_header=False,
        limit_concurrency=settings.max_connections,
        timeout_graceful_shutdown=10,
        log_config=None,  # keep the process's logging: stderr only (entry.configure_logging)
    )


def _warm_up(deadline_s: float = 6 * 3600) -> None:
    """Load the index and both models with one search, once setup has them on disk, so the
    first user does not wait for that."""
    from snow_docs_mcp import config, server, setup

    started = time.monotonic()
    release = config.default_release()
    while not setup.search_ready(release):
        if time.monotonic() - started > deadline_s:
            logger.warning("warm-up gave up: %s is still not set up", release)
            return
        time.sleep(1.0)
    result = server.snow_docs_search("how is incident priority calculated", limit=1)
    if result.ok:
        _warm.set()
        logger.info("warm: first search answered %.1f s after start", time.monotonic() - started)
    else:
        logger.warning("warm-up search failed: %s", result.message)


def serve(settings: Settings) -> None:
    """Serve until stopped (SIGTERM/SIGINT finish open requests first)."""
    import uvicorn

    from snow_docs_mcp import config

    app = build_app(settings)
    loopback = settings.host in ("127.0.0.1", "::1", "localhost")
    if not loopback and not settings.allowed_hosts:
        logger.warning(
            "bound to %s with no SNOW_DOCS_ALLOWED_HOSTS: every Host header is accepted",
            settings.host,
        )
    logger.info(
        "snow-docs-mcp %s serving Streamable HTTP at http://%s:%d%s (data: %s)",
        config.VERSION,
        settings.host,
        settings.port,
        MCP_PATH,
        config.data_home(),
    )
    threading.Thread(target=_warm_up, name="snow-docs-warm-up", daemon=True).start()
    uvicorn.Server(uvicorn_config(app, settings)).run()
