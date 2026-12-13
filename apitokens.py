"""API tokens for the MCP endpoint (POST /mcp).

Tokens are made and revoked on the web page (Hardware bar -> AI assistants). Only a SHA-256 hash of each token is kept, so
a token is shown once, when it's made. A client sends it as `Authorization: Bearer <token>`.

Rule: while no token exists, /mcp is open to anything that can reach the Pi (as before). Once one exists, every /mcp
request needs a valid token. Each token has a scope: "read" (only the read-only tools are listed and callable) or "full"
(everything the web page can do).

Tokens guard /mcp only. The web page and its /api/* endpoints have no login: anyone who can open the page can also
make a token. Keep the Pi on a network you trust.
"""
import hashlib
import secrets
import sqlite3
import time

PREFIX = "airscan_"
SCOPES = ("read", "full")


def ensure_table(c):
    c.execute("""CREATE TABLE IF NOT EXISTS api_tokens (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, hint TEXT, hash TEXT UNIQUE,
                 scope TEXT, created REAL, last_used REAL, last_ip TEXT)""")


def _hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def create(c, name, scope="full"):
    """New token -> (row dict, token). The token itself is never stored."""
    name = (str(name or "").strip() or "token")[:60]
    if scope not in SCOPES: raise ValueError("scope must be read or full")
    ensure_table(c)
    token = PREFIX + secrets.token_urlsafe(32)
    cur = c.execute("INSERT INTO api_tokens (name, hint, hash, scope, created) VALUES (?, ?, ?, ?, ?)",
                    (name, token[:len(PREFIX) + 4] + "…" + token[-4:], _hash(token), scope, time.time()))
    c.commit()
    return get(c, cur.lastrowid), token


def get(c, tid):
    return next((t for t in list_tokens(c) if t["id"] == tid), None)


def list_tokens(c):
    try:
        rows = c.execute("SELECT id, name, hint, scope, created, last_used, last_ip FROM api_tokens ORDER BY id").fetchall()
    except sqlite3.OperationalError:
        return []
    return [dict(zip(("id", "name", "hint", "scope", "created", "last_used", "last_ip"), r)) for r in rows]


def revoke(c, tid):
    ensure_table(c)
    n = c.execute("DELETE FROM api_tokens WHERE id = ?", (int(tid),)).rowcount
    c.commit()
    return n > 0


def any_tokens(c):
    try: return c.execute("SELECT 1 FROM api_tokens LIMIT 1").fetchone() is not None
    except sqlite3.OperationalError: return False


_SEEN = {}          # id -> last time we wrote last_used (write at most once a minute per token)


def check(c, auth_header, ip=""):
    """-> (ok, scope, why). Open (scope 'full') when no token exists."""
    if not any_tokens(c): return True, "full", "no tokens configured"
    h = (auth_header or "").strip()
    if not h.lower().startswith("bearer "): return False, None, "missing bearer token"
    row = c.execute("SELECT id, scope FROM api_tokens WHERE hash = ?", (_hash(h[7:].strip()),)).fetchone()
    if not row: return False, None, "invalid or revoked token"
    tid, scope = row
    now = time.time()
    if now - _SEEN.get(tid, 0) > 60:
        _SEEN[tid] = now
        try:
            c.execute("UPDATE api_tokens SET last_used = ?, last_ip = ? WHERE id = ?", (now, ip, tid)); c.commit()
        except sqlite3.OperationalError:
            pass                                    # database busy: the usage stamp can wait
    return True, scope, "ok"
