"""Persistência em SQLite: oportunidades, trades, saldos e eventos."""
from __future__ import annotations

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
  id INTEGER PRIMARY KEY, ts REAL, kind TEXT, description TEXT,
  profit_quote REAL, profit_pct REAL, executed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS trades (
  id INTEGER PRIMARY KEY, ts REAL, kind TEXT, mode TEXT, description TEXT,
  expected_profit REAL, realized_profit REAL, success INTEGER, details TEXT);
CREATE TABLE IF NOT EXISTS balances (
  id INTEGER PRIMARY KEY, ts REAL, exchange TEXT, currency TEXT, amount REAL);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts REAL, level TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS idx_trades_ts ON trades(ts);
CREATE INDEX IF NOT EXISTS idx_opps_ts ON opportunities(ts);
"""


class Storage:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    def opportunity(self, kind: str, desc: str, profit: float, pct: float, executed: bool) -> None:
        self.db.execute("INSERT INTO opportunities(ts,kind,description,profit_quote,profit_pct,executed) "
                        "VALUES (?,?,?,?,?,?)", (time.time(), kind, desc, profit, pct, int(executed)))
        self.db.commit()

    def trade(self, kind: str, mode: str, desc: str, expected: float, realized: float,
              success: bool, details: dict) -> None:
        self.db.execute("INSERT INTO trades(ts,kind,mode,description,expected_profit,realized_profit,success,details) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (time.time(), kind, mode, desc, expected, realized, int(success),
                         json.dumps(details, default=str)))
        self.db.commit()

    def balances(self, exchange: str, bal: dict[str, float]) -> None:
        now = time.time()
        self.db.executemany("INSERT INTO balances(ts,exchange,currency,amount) VALUES (?,?,?,?)",
                            [(now, exchange, c, a) for c, a in bal.items() if a])
        self.db.commit()

    def event(self, level: str, msg: str) -> None:
        self.db.execute("INSERT INTO events(ts,level,message) VALUES (?,?,?)", (time.time(), level, msg))
        self.db.commit()

    def stats(self, since: float = 0) -> dict:
        r = self.db.execute("SELECT COUNT(*) n, COALESCE(SUM(realized_profit),0) pnl, "
                            "COALESCE(SUM(success),0) ok FROM trades WHERE ts>=?", (since,)).fetchone()
        o = self.db.execute("SELECT COUNT(*) n FROM opportunities WHERE ts>=?", (since,)).fetchone()
        by_kind = {row["kind"]: {"trades": row["n"], "pnl": row["pnl"]} for row in self.db.execute(
            "SELECT kind, COUNT(*) n, SUM(realized_profit) pnl FROM trades WHERE ts>=? GROUP BY kind", (since,))}
        return {"trades": r["n"], "successful": r["ok"], "realized_pnl": r["pnl"],
                "opportunities_seen": o["n"], "by_kind": by_kind}

    def recent_trades(self, limit: int = 20) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT ts,kind,mode,description,expected_profit,realized_profit,success "
            "FROM trades ORDER BY id DESC LIMIT ?", (limit,))]
