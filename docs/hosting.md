# Hosting ServiceNow Docs as a connector

One server on a small VPS serves everyone, as a custom connector in claude.ai, Claude Desktop
and the Claude mobile apps. Nobody installs anything, and an update reaches every user the
moment the server is updated.

This guide sets it up on an OVH **VPS-2** (4 shared vCores, 8 GB RAM, 75 GB NVMe) with
Ubuntu 24.04. Any Linux machine with the same or more works the same way.

What the hosted server is and is not:

- **Read-only.** It searches the docs index on its own disk. It never contacts a ServiceNow
  instance and has no accounts, sign-in or credentials. Authorization and cookie headers are
  dropped before anything reads them.
- **The same tools as the extension**, except the two ServiceNow SDK tools: they read the
  user's own computer, which a hosted server cannot see. Claude is told so in the server
  instructions.
- **Stateless.** Every request stands alone, so a restart (an update) breaks no conversation.
  A client that uses the 2026-07-28 MCP protocol needs no session at all. An older client can't
  be asked to fill in the task card's form, so the card shows those fields open.
- **No "a newer version is out" note.** You update the server; its users have nothing to do.
- **Docs updates are automatic,** as in the extension: the server checks for a newer docs
  snapshot daily, downloads it in the background and switches over.

## Sizing

Measured on a Mac (Apple M5 Pro) with `scripts/load_http.py` against the real indexes; see
[Measurements](#measurements). What matters for the VPS:

- **Memory:** both releases' indexes and the two models stay in memory: 2.0 to 2.6 GB
  after warm-up with the default release, 2.5 GB at most under 10 clients at once, and 3.3 GB
  once both releases have been searched and compared. 8 GB leaves room; the service is capped
  at 7 GB.
- **Disk:** about 3.5 GB for the two indexes, 1.2 GB for the models, and room for one more
  index while a docs update downloads: 10 GB is plenty.
- **CPU:** a search spends most of its time in the reranker, which runs one search at a time
  on all cores, so parallel searches queue. On the Mac: about 1 second per search and about
  3,600 searches an hour. 4 shared vCores are several times slower: expect 2 to 3 seconds per
  search and roughly 1,200 to 1,800 an hour, against about 500 an hour for 200 active users.
  A burst of 10 at once then waits up to about 30 seconds, where a search answers "busy"
  instead. Run the load script on the VPS to know; `SNOW_DOCS_RERANK=fast` cuts the work
  per search by about 45%.

## 1. The machine

As root (or with `sudo`) on a fresh Ubuntu 24.04:

```bash
apt update && apt upgrade -y
apt install -y git curl ufw
```

The firewall: SSH, and HTTP and HTTPS for Caddy. The server's own port stays closed. It
listens on 127.0.0.1 only.

```bash
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw enable
```

Point a DNS name at the VPS (an `A` record, and `AAAA` for IPv6), e.g.
`docs.example.com`. Caddy needs it to get a certificate. This guide uses `docs.example.com`
throughout: replace it with yours.

## 2. uv, a service user and the server

uv for everyone, in `/usr/local/bin`:

```bash
curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh
```

A user that owns the code and the data and nothing else, and the folders:

```bash
useradd --system --create-home --home-dir /opt/snow-docs --shell /usr/sbin/nologin snowdocs
install -d -o snowdocs -g snowdocs -m 750 /var/lib/snow-docs
```

The code, at a release tag (the newest is on the
[releases page](https://github.com/dayiqb/servicenow-docs-mcp/releases)):

```bash
sudo -u snowdocs git clone https://github.com/dayiqb/servicenow-docs-mcp.git /opt/snow-docs/app
cd /opt/snow-docs/app
sudo -u snowdocs git checkout v2.57.0
sudo -u snowdocs uv sync --frozen --no-dev
```

`uv sync` installs Python 3.11 for the `snowdocs` user, and the server's dependencies in
`/opt/snow-docs/app/.venv`.

Download the docs and the models now (about 2.3 GB, 5 to 15 minutes), so the first user doesn't
wait for them:

```bash
sudo -u snowdocs env SNOW_DOCS_HOME=/var/lib/snow-docs HF_HOME=/var/lib/snow-docs/hf \
  /opt/snow-docs/app/.venv/bin/snow-docs-mcp setup all
```

## 3. The service

`/etc/systemd/system/snow-docs.service`:

```ini
[Unit]
Description=ServiceNow Docs MCP server (hosted)
After=network-online.target
Wants=network-online.target

[Service]
User=snowdocs
Group=snowdocs
WorkingDirectory=/opt/snow-docs/app
ExecStart=/opt/snow-docs/app/.venv/bin/snow-docs-mcp --http
Environment=SNOW_DOCS_HOME=/var/lib/snow-docs
Environment=HF_HOME=/var/lib/snow-docs/hf
Environment=SNOW_DOCS_HOST=127.0.0.1
Environment=SNOW_DOCS_PORT=8000
Environment=SNOW_DOCS_ALLOWED_HOSTS=docs.example.com
Environment=SNOW_DOCS_TRUSTED_PROXIES=127.0.0.1,::1
# Optional: Environment=SNOW_DOCS_RELEASE=brazil   (the default release; australia if unset)
Restart=on-failure
RestartSec=5
TimeoutStopSec=20

# Hardening: the server reads its code, writes only its data folder.
NoNewPrivileges=true
ProtectSystem=strict
ReadWritePaths=/var/lib/snow-docs
ProtectHome=true
PrivateTmp=true
PrivateDevices=true
ProtectKernelTunables=true
ProtectKernelModules=true
ProtectControlGroups=true
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
RestrictNamespaces=true
LockPersonality=true
MemoryMax=7G

[Install]
WantedBy=multi-user.target
```

`ProtectHome=true` hides `/home` and `/root`, not `/opt`, where the `snowdocs` user's Python
lives.

```bash
systemctl daemon-reload
systemctl enable --now snow-docs
journalctl -u snow-docs -f
```

The log says `serving Streamable HTTP at http://127.0.0.1:8000/mcp`, then
`warm: first search answered ...` once the index and models are loaded. Check it locally:

```bash
curl -s http://127.0.0.1:8000/health
```

`{"status": "ok", "version": "2.57.0", "release": "australia", "ready": true, "warm": true}`.
`ready` means the docs are on disk; `warm` means they are loaded and a search has run.

## 4. Caddy in front, for HTTPS

Install Caddy from its own repository
([caddyserver.com/docs/install](https://caddyserver.com/docs/install)):

```bash
apt install -y debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | tee /etc/apt/sources.list.d/caddy-stable.list
chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg /etc/apt/sources.list.d/caddy-stable.list
apt update && apt install -y caddy
```

`/etc/caddy/Caddyfile`:

```caddyfile
docs.example.com {
	request_body {
		max_size 1MB
	}
	reverse_proxy 127.0.0.1:8000
}
```

```bash
systemctl reload caddy
curl -s https://docs.example.com/health
```

Caddy gets and renews the certificate by itself. It passes the `Host` header through (checked
against `SNOW_DOCS_ALLOWED_HOSTS`) and replaces any `X-Forwarded-For` a client sent with the
client's real address. The server believes that header only from `SNOW_DOCS_TRUSTED_PROXIES`,
that is, from Caddy on the same machine.

## 5. Adding the connector

The URL is `https://docs.example.com/mcp`. It has no sign-in.

- **claude.ai, Claude Desktop and mobile** (one setting for all three): **Settings →
  Connectors → Add custom connector**, a name ("ServiceNow Docs") and the URL. Leave the
  advanced OAuth fields empty. On a Team or Enterprise plan an owner adds it for the
  organization, and members then turn it on for themselves.
- **Claude Code**: `claude mcp add --transport http servicenow-docs https://docs.example.com/mcp`

Then ask a ServiceNow question; Claude calls `snow_docs_search` first.

claude.ai, Desktop and mobile don't connect from the user's computer but from Anthropic's
servers, so the server must be reachable from the internet over HTTPS, and those users arrive
from a few shared addresses. Keep that in mind for the rate limit (next section).

## 6. Limits and abuse

| Setting | Default | What it does |
| --- | --- | --- |
| `SNOW_DOCS_RATE_LIMIT` | 120 | Requests per minute per client address; past it, `429` with `Retry-After`. claude.ai users share Anthropic's addresses, so this is per group of users, not per user. 120 is above what the reranker can answer, so it stops one address hammering the server without throttling normal use. |
| `SNOW_DOCS_TRUSTED_PROXIES` | none | Addresses whose `X-Forwarded-For` is believed. Behind Caddy: `127.0.0.1,::1`. Without it every request counts against Caddy's address. |
| `SNOW_DOCS_MAX_BODY_BYTES` | 1048576 | Largest request body; past it, `413`. A whole script for `snow_docs_check_script` fits easily. |
| `SNOW_DOCS_ALLOWED_HOSTS` | none | `Host` header values to accept; others get `421`. Unset with a loopback address: localhost names only. |
| `SNOW_DOCS_RERANK_WAIT` | 30 | Seconds a search waits for the searches before it. |
| `SNOW_DOCS_RERANK_MAX_WAITING` | 16 | Searches that may wait at once. Past either limit a search answers "busy, try again in a few seconds" at once, so one burst cannot stall everyone. |
| `SNOW_DOCS_MAX_CONNECTIONS` | 100 | Open connections; past it, `503`. |
| `SNOW_DOCS_RERANK` | standard | `fast` scores 20 candidates on 500 characters instead of 25 on 800: about 45% less work per search for a small loss in ranking. For a slow or overloaded VPS. |

The server logs no requests: no addresses, no paths, nothing a client sent. `journalctl -u
snow-docs` shows start, warm-up, docs updates and errors.

## 7. Updating to a new release

```bash
cd /opt/snow-docs/app
sudo -u snowdocs git fetch --tags
sudo -u snowdocs git checkout v2.58.0        # the new tag
sudo -u snowdocs uv sync --frozen --no-dev
systemctl restart snow-docs
curl -s https://docs.example.com/health      # "version" is the new one once it answers
```

A restart takes about as long as the cold start (see [Measurements](#measurements)), and
searches in that window fail: update at a quiet hour. Docs snapshots need no step: the server
installs them by itself.

To go back, check out the previous tag and do the same.

## Measurements

`scripts/load_http.py --launch` starts the server in HTTP mode against an existing data
folder, measures the cold start (launch to the first answered search) and memory, then
searches with 1 client and with 10 clients at once (20 searches each, 20 different questions):

```bash
uv run --frozen python scripts/load_http.py --launch --clients 10 --searches 20
```

Against a running server: `--url https://docs.example.com/mcp` (raise `SNOW_DOCS_RATE_LIMIT`
there first: every client of the script comes from one address).

Mac (Apple M5 Pro, 18 cores, 48 GB), 2026-12-17, both releases' 2026-11-06 snapshots on
disk, other programs running (load average about 6). Latency is measured at the client, over
HTTP, for `snow_docs_search` with `limit` 5:

| | Result |
| --- | --- |
| Cold start: launch to the first answered search (index and models on disk) | 5.7 s |
| Resident memory after warm-up (default release) | 2.0 to 2.6 GB |
| Resident memory, most seen under 10 clients at once | 2.5 GB |
| Resident memory once both releases are searched and compared | 3.3 GB |
| 1 client, 20 searches one after another: p50 / p95 / max | 0.97 / 1.31 / 1.32 s |
| 10 clients at once, 20 searches each: p50 / p95 / max | 8.8 / 16.8 / 24.3 s |
| Throughput, 1 client / 10 clients | 3,540 / 3,710 searches an hour |
| Failed or "busy" | 0 of 220 |

With 10 clients at once the throughput stays the same and each search waits for the ones
before it: the reranker runs one search at a time, by design (each one run alongside would add
about half a GB of memory). The first search of the other release takes about 1.7 s, as its index
loads.
