"""Proteções: drawdown máximo desde o pico, perda diária e kill switch."""
from __future__ import annotations

import os
from datetime import datetime, timezone

from .config import RiskCfg


class Risk:
    def __init__(self, cfg: RiskCfg):
        self.cfg = cfg
        self.peak = 0.0
        self.day = ""
        self.day_start = 0.0
        self.halted = ""

    def check(self, equity: float) -> str:
        """Devolve o motivo para parar ('' = pode operar)."""
        if os.path.exists(self.cfg.kill_switch_file):
            return "kill switch ativo"
        if self.halted:
            return self.halted
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        if today != self.day:
            self.day, self.day_start = today, equity
        self.peak = max(self.peak, equity)
        dd = (1 - equity / self.peak) * 100 if self.peak else 0
        if dd >= self.cfg.max_drawdown_pct:
            self.halted = f"queda de {dd:.1f}% desde o pico"
        elif self.day_start - equity >= self.cfg.max_daily_loss_usd:
            self.halted = f"perda diária de {self.day_start - equity:.2f} $"
        return self.halted
