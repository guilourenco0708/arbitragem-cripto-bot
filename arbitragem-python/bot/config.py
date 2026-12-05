"""Carregamento da configuração YAML com substituição de variáveis de ambiente (${VAR})."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any

import yaml

_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


@dataclass
class ExchangeCfg:
    id: str
    api_key: str = ""
    secret: str = ""
    password: str = ""
    taker_fee: float | None = None   # sobrescreve a taxa do ccxt (ex.: 0.001 = 0,1%)
    paper_balances: dict[str, float] = field(default_factory=dict)
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class CrossCfg:
    enabled: bool = True
    symbols: list[str] = field(default_factory=lambda: ["BTC/USDT", "ETH/USDT"])
    min_profit_pct: float = 0.15
    max_trade_quote: float = 200.0
    min_trade_quote: float = 15.0
    unwind_on_partial: bool = True
    slippage_buffer_pct: float = 0.05


@dataclass
class TriangularCfg:
    enabled: bool = True
    exchanges: list[str] = field(default_factory=list)  # vazio = todas
    start_currencies: list[str] = field(default_factory=lambda: ["USDT"])
    min_profit_pct: float = 0.2
    max_trade_quote: float = 100.0
    min_trade_quote: float = 15.0
    min_quote_volume_24h: float = 500_000.0
    max_cycles_to_check: int = 15
    max_markets: int = 150
    every_n_loops: int = 3
    slippage_buffer_pct: float = 0.05
    rebuild_cycles_minutes: int = 60


@dataclass
class RiskCfg:
    max_daily_loss_quote: float = 25.0
    max_consecutive_failures: int = 5
    pause_minutes_after_failures: int = 15
    max_orderbook_age_ms: int = 3000
    exchange_error_cooldown_s: int = 60
    max_open_exposure_quote: float = 500.0
    kill_switch_file: str = "data/STOP"
    min_quote_reserve_pct: float = 5.0


@dataclass
class TelegramCfg:
    enabled: bool = False
    token: str = ""
    chat_id: str = ""


@dataclass
class Config:
    mode: str = "paper"   # paper | live
    loop_interval_s: float = 2.0
    orderbook_depth: int = 20
    db_path: str = "data/arbbot.sqlite"
    log_level: str = "INFO"
    log_file: str = "data/arbbot.log"
    status_port: int = 8080
    balance_snapshot_minutes: int = 15
    daily_report_hour_utc: int = 0
    imbalance_alert_pct: float = 80.0
    exchanges: list[ExchangeCfg] = field(default_factory=list)
    cross: CrossCfg = field(default_factory=CrossCfg)
    triangular: TriangularCfg = field(default_factory=TriangularCfg)
    risk: RiskCfg = field(default_factory=RiskCfg)
    telegram: TelegramCfg = field(default_factory=TelegramCfg)

    @property
    def live(self) -> bool:
        return self.mode == "live"


def load_config(path: str) -> Config:
    with open(path, "r", encoding="utf-8") as f:
        raw = _expand(yaml.safe_load(f) or {})

    cfg = Config(**{k: v for k, v in raw.items()
                    if k not in ("exchanges", "cross", "triangular", "risk", "telegram")})
    cfg.exchanges = [ExchangeCfg(**e) for e in raw.get("exchanges", [])]
    cfg.cross = CrossCfg(**raw.get("cross", {}))
    cfg.triangular = TriangularCfg(**raw.get("triangular", {}))
    cfg.risk = RiskCfg(**raw.get("risk", {}))
    cfg.telegram = TelegramCfg(**raw.get("telegram", {}))

    if cfg.mode not in ("paper", "live"):
        raise ValueError("mode tem de ser 'paper' ou 'live'")
    if not cfg.exchanges:
        raise ValueError("Configure pelo menos uma exchange")
    if cfg.live:
        missing = [e.id for e in cfg.exchanges if not (e.api_key and e.secret)]
        if missing:
            raise ValueError(f"Modo live sem chaves API para: {', '.join(missing)}")
    return cfg
