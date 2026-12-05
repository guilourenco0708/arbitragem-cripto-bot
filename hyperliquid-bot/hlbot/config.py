"""Configuração YAML com variáveis de ambiente (${VAR})."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, fields

import yaml

_ENV = re.compile(r"\$\{([A-Z0-9_]+)(?::-([^}]*))?\}")


def _expand(v):
    if isinstance(v, str):
        return _ENV.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), v)
    if isinstance(v, dict):
        return {k: _expand(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_expand(x) for x in v]
    return v


@dataclass
class SelectionCfg:
    top_n: int = 10
    min_account_value: float = 50_000
    min_month_roi: float = 0.05          # 5% nos últimos 30 dias
    max_month_roi: float = 3.0           # exclui "lotarias" de +300%
    min_month_volume: float = 1_000_000  # só traders ativos
    require_positive_all_time: bool = True
    max_trader_leverage: float = 25.0    # ignora quem está alavancado demais
    weighting: str = "score"             # score | equal
    reselect_hours: float = 12
    include: list[str] = field(default_factory=list)   # endereços sempre seguidos
    exclude: list[str] = field(default_factory=list)   # endereços nunca seguidos


@dataclass
class IndexCfg:
    copy_ratio: float = 1.0          # 1.0 = mesma alavancagem média dos traders
    min_agree: int = 2               # nº mínimo de traders no mesmo sentido
    min_exposure: float = 0.02       # ignora exposições minúsculas (em x de alavancagem)
    max_coin_leverage: float = 1.0   # máximo por moeda (notional / capital)
    max_total_leverage: float = 3.0  # máximo somado de todas as posições
    blocked_coins: list[str] = field(default_factory=list)


@dataclass
class ExecCfg:
    rebalance_seconds: int = 60
    min_trade_usd: float = 12.0          # mínimo da Hyperliquid é 10 $
    rebalance_threshold: float = 0.15    # só ajusta se a diferença > 15% da posição
    slippage: float = 0.005              # preço-limite das ordens IOC
    taker_fee: float = 0.00045
    exchange_leverage: int = 5           # alavancagem definida na conta (cross)


@dataclass
class RiskCfg:
    max_drawdown_pct: float = 15.0   # fecha tudo e pára se cair X% do pico
    max_daily_loss_usd: float = 100.0
    kill_switch_file: str = "data/STOP"


@dataclass
class TelegramCfg:
    enabled: bool = False
    token: str = ""
    chat_id: str = ""


@dataclass
class Config:
    mode: str = "paper"                  # paper | live
    paper_capital: float = 1000.0
    account_address: str = ""            # endereço principal (live)
    agent_private_key: str = ""          # chave da API wallet (live) — não pode levantar fundos
    api_url: str = "https://api.hyperliquid.xyz"
    db_path: str = "data/hlbot.sqlite"
    log_file: str = "data/hlbot.log"
    log_level: str = "INFO"
    selection: SelectionCfg = field(default_factory=SelectionCfg)
    index: IndexCfg = field(default_factory=IndexCfg)
    execution: ExecCfg = field(default_factory=ExecCfg)
    risk: RiskCfg = field(default_factory=RiskCfg)
    telegram: TelegramCfg = field(default_factory=TelegramCfg)

    @property
    def live(self) -> bool:
        return self.mode == "live"


_SUB = {"selection": SelectionCfg, "index": IndexCfg, "execution": ExecCfg, "risk": RiskCfg, "telegram": TelegramCfg}


def load_config(path: str) -> Config:
    with open(path, encoding="utf-8") as f:
        raw = _expand(yaml.safe_load(f) or {})
    known = {f.name for f in fields(Config)}
    cfg = Config(**{k: v for k, v in raw.items() if k in known and k not in _SUB})
    for k, cls in _SUB.items():
        setattr(cfg, k, cls(**(raw.get(k) or {})))
    if cfg.mode not in ("paper", "live"):
        raise ValueError("mode tem de ser 'paper' ou 'live'")
    if cfg.live and not (cfg.account_address and cfg.agent_private_key):
        raise ValueError("Modo live precisa de account_address e agent_private_key")
    return cfg
