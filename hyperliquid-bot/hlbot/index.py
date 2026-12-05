"""Constrói o índice: exposição média ponderada dos traders, com consenso e limites de risco."""
from __future__ import annotations

from dataclasses import dataclass, field

from .config import IndexCfg


@dataclass
class TraderState:
    address: str
    weight: float
    equity: float
    exposures: dict[str, float]          # coin -> notional/equity (com sinal; + long, − short)
    leverage: float = 0.0

    @classmethod
    def from_clearinghouse(cls, address: str, weight: float, state: dict, marks: dict[str, float]) -> "TraderState":
        equity = float(state.get("marginSummary", {}).get("accountValue") or 0)
        exp: dict[str, float] = {}
        for ap in state.get("assetPositions", []):
            p = ap.get("position", ap)
            coin, szi = p["coin"], float(p["szi"])
            px = marks.get(coin) or float(p.get("entryPx") or 0)
            if equity > 0 and szi:
                exp[coin] = exp.get(coin, 0) + szi * px / equity
        return cls(address, weight, equity, exp, sum(abs(v) for v in exp.values()))


@dataclass
class IndexTarget:
    leverage: dict[str, float] = field(default_factory=dict)   # coin -> alavancagem-alvo (com sinal)
    raw: dict[str, float] = field(default_factory=dict)        # antes de filtros
    agree: dict[str, tuple[int, int]] = field(default_factory=dict)  # coin -> (nº long, nº short)
    scale: float = 1.0

    @property
    def gross(self) -> float:
        return sum(abs(v) for v in self.leverage.values())


def build_index(states: list[TraderState], cfg: IndexCfg, tradable: set[str] | None = None) -> IndexTarget:
    out = IndexTarget()
    wsum = sum(s.weight for s in states) or 1
    for s in states:
        for coin, e in s.exposures.items():
            out.raw[coin] = out.raw.get(coin, 0) + e * s.weight / wsum
            lo, sh = out.agree.get(coin, (0, 0))
            out.agree[coin] = (lo + (e > 0), sh + (e < 0))
    blocked = set(cfg.blocked_coins)
    for coin, e in out.raw.items():
        lo, sh = out.agree[coin]
        same_side = lo if e > 0 else sh
        if coin in blocked or (tradable is not None and coin not in tradable):
            continue
        if abs(e) < cfg.min_exposure or same_side < cfg.min_agree:
            continue
        lev = e * cfg.copy_ratio
        out.leverage[coin] = max(-cfg.max_coin_leverage, min(cfg.max_coin_leverage, lev))
    if out.gross > cfg.max_total_leverage:
        out.scale = cfg.max_total_leverage / out.gross
        out.leverage = {c: v * out.scale for c, v in out.leverage.items()}
    return out


@dataclass
class Order:
    coin: str
    delta_usd: float       # + compra, − venda
    target_usd: float
    current_usd: float
    reason: str


def plan_orders(target: IndexTarget, equity: float, current: dict[str, float],
                min_trade_usd: float, threshold: float) -> list[Order]:
    """current: coin -> notional atual (com sinal). Devolve ordens para aproximar do alvo."""
    orders = []
    for coin in sorted(set(target.leverage) | {c for c, v in current.items() if v}):
        tgt = target.leverage.get(coin, 0.0) * equity
        cur = current.get(coin, 0.0)
        delta = tgt - cur
        if abs(delta) < min_trade_usd:
            continue
        if tgt == 0:
            reason = "fechar: os traders saíram"
        elif cur == 0:
            reason = "abrir"
        elif (tgt > 0) != (cur > 0):
            reason = "inverter sentido"
        else:
            if abs(delta) < threshold * max(abs(tgt), abs(cur)):
                continue
            reason = "aumentar" if abs(tgt) > abs(cur) else "reduzir"
        orders.append(Order(coin, delta, tgt, cur, reason))
    # reduzir primeiro liberta margem para abrir
    return sorted(orders, key=lambda o: abs(o.target_usd) >= abs(o.current_usd))
