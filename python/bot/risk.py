"""Gestão de risco: perda diária máxima, pausa após falhas, kill switch e verificações pré-trade."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone

from .config import RiskCfg

log = logging.getLogger("risk")


class RiskManager:
    def __init__(self, cfg: RiskCfg):
        self.cfg = cfg
        self.day = self._today()
        self.daily_pnl = 0.0
        self.daily_trades = 0
        self.consecutive_failures = 0
        self.paused_until = 0.0
        self.halted_reason = ""

    @staticmethod
    def _today() -> str:
        return datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def _roll_day(self) -> None:
        today = self._today()
        if today != self.day:
            log.info("Novo dia UTC: reinício dos contadores (PnL de ontem %.4f)", self.daily_pnl)
            self.day, self.daily_pnl, self.daily_trades = today, 0.0, 0
            if self.halted_reason.startswith("perda diária"):
                self.halted_reason = ""

    def can_trade(self) -> tuple[bool, str]:
        self._roll_day()
        if os.path.exists(self.cfg.kill_switch_file):
            return False, f"kill switch ativo ({self.cfg.kill_switch_file})"
        if self.halted_reason:
            return False, self.halted_reason
        if time.time() < self.paused_until:
            return False, f"em pausa por mais {int(self.paused_until - time.time())}s"
        return True, ""

    def book_fresh(self, age_ms: float) -> bool:
        return age_ms <= self.cfg.max_orderbook_age_ms

    def record(self, pnl: float, success: bool) -> None:
        self._roll_day()
        self.daily_pnl += pnl
        self.daily_trades += 1
        if success:
            self.consecutive_failures = 0
        else:
            self.consecutive_failures += 1
            if self.consecutive_failures >= self.cfg.max_consecutive_failures:
                self.paused_until = time.time() + self.cfg.pause_minutes_after_failures * 60
                log.warning("%d falhas seguidas: pausa de %d min", self.consecutive_failures,
                            self.cfg.pause_minutes_after_failures)
                self.consecutive_failures = 0
        if self.daily_pnl <= -abs(self.cfg.max_daily_loss_quote):
            self.halted_reason = f"perda diária máxima atingida ({self.daily_pnl:.2f})"
            log.error(self.halted_reason)

    def snapshot(self) -> dict:
        ok, why = self.can_trade()
        return {"day": self.day, "daily_pnl": round(self.daily_pnl, 6), "daily_trades": self.daily_trades,
                "trading_allowed": ok, "blocked_reason": why}
