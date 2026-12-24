"""API tokens: only hashes stored, scopes, revocation, and the open-until-first-token rule."""
import sqlite3
import apitokens as T


def test_tokens(tmp_path):
    c = sqlite3.connect(tmp_path / "t.db")
    assert T.check(c, None) == (True, "full", "no tokens configured")
    row, tok = T.create(c, "  Claude on the laptop  ", "read")
    assert row["name"] == "Claude on the laptop" and row["scope"] == "read" and row["last_used"] is None
    assert tok.startswith(T.PREFIX) and len(tok) > 40 and tok[-4:] in row["hint"]
    dump = "\n".join(c.iterdump())
    assert tok not in dump and tok[len(T.PREFIX) + 4:-4] not in dump           # never stored in clear
    assert T.check(c, None)[0] is False and T.check(c, "Basic abc")[0] is False and T.check(c, "Bearer nope")[0] is False
    assert T.check(c, "Bearer " + tok, "10.0.0.5") == (True, "read", "ok")
    assert T.check(c, "bearer  " + tok + " ")[0]                              # case and spacing tolerant
    assert T.list_tokens(c)[0]["last_ip"] == "10.0.0.5"
    _, tok2 = T.create(c, "", "full"); assert tok2 != tok and T.list_tokens(c)[1]["name"] == "token"
    try: T.create(c, "x", "admin"); raise AssertionError
    except ValueError: pass
    assert T.revoke(c, row["id"]) and not T.revoke(c, row["id"])
    assert T.check(c, "Bearer " + tok)[0] is False and T.check(c, "Bearer " + tok2) == (True, "full", "ok")
    T.revoke(c, T.list_tokens(c)[0]["id"])
    assert T.check(c, None)[0] is True
