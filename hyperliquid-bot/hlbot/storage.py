from __future__ import annotations

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS equity (ts REAL, equity REAL, gross_leverage REAL);
CREATE TABLE IF NOT EXISTS fills (ts REAL, mode TEXT, coin TEXT, size REAL, price REAL, fee REAL, realized REAL, reason TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS traders (ts REAL, address TEXT, score REAL, weight REAL, account_value REAL, roi_month REAL);
CREATE TABLE IF NOT EXISTS events (ts REAL, level TEXT, message TEXT);
"""


class Storage:
    def __init__(self, path: str):
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def _ins(self, table: str, *vals) -> None:
        self.db.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(vals))})", vals)
        self.db.commit()

    def equity(self, eq: float, lev: float) -> None:
        self._ins("equity", time.time(), eq, lev)

    def fill(self, mode, f, reason) -> None:
        self._ins("fills", time.time(), mode, f.coin, f.size, f.price, f.fee, f.realized, reason, f.error)

    def traders(self, ts) -> None:
        now = time.time()
        self.db.executemany("INSERT INTO traders VALUES (?,?,?,?,?,?)",
                            [(now, t.address, t.score, t.weight, t.account_value, t.roi_month) for t in ts])
        self.db.commit()

    def event(self, level, msg) -> None:
        self._ins("events", time.time(), level, msg)

    def summary(self) -> dict:
        first = self.db.execute("SELECT equity FROM equity ORDER BY ts LIMIT 1").fetchone()
        last = self.db.execute("SELECT equity, gross_leverage FROM equity ORDER BY ts DESC LIMIT 1").fetchone()
        f = self.db.execute("SELECT COUNT(*) n, COALESCE(SUM(fee),0) fees FROM fills WHERE error=''").fetchone()
        recent = [dict(r) for r in self.db.execute("SELECT * FROM fills ORDER BY ts DESC LIMIT 15")]
        return {"start_equity": first and first[0], "equity": last and last[0], "gross_leverage": last and last[1],
                "fills": f["n"], "fees": f["fees"], "recent": json.loads(json.dumps(recent, default=str))}
