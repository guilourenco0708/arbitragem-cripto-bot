"""Carteira simulada (paper) e real (live, via SDK oficial com API wallet)."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field

log = logging.getLogger("portfolio")


@dataclass
class Fill:
    coin: str
    size: float          # com sinal
    price: float
    fee: float
    realized: float = 0.0
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and self.size != 0


def round_size(sz: float, decimals: int) -> float:
    return round(sz, decimals)


def round_price(px: float, sz_decimals: int) -> float:
    """Regra da Hyperliquid para perpétuos: 5 algarismos significativos e no máx. 6 - szDecimals casas."""
    return round(float(f"{px:.5g}"), max(0, 6 - sz_decimals))


@dataclass
class PaperPortfolio:
    cash: float
    fee_rate: float
    slippage_bps: float = 3.0
    positions: dict[str, dict] = field(default_factory=dict)   # coin -> {sz, entry}
    fees_paid: float = 0.0
    funding_paid: float = 0.0
    realized: float = 0.0
    last_funding_ts: float = field(default_factory=time.time)

    def equity(self, marks: dict[str, float]) -> float:
        return self.cash + sum(p["sz"] * (marks.get(c, p["entry"]) - p["entry"]) for c, p in self.positions.items())

    def notionals(self, marks: dict[str, float]) -> dict[str, float]:
        return {c: p["sz"] * marks.get(c, p["entry"]) for c, p in self.positions.items()}

    def apply_funding(self, market: dict[str, dict]) -> float:
        """Funding da Hyperliquid é horário: longs pagam quando a taxa é positiva."""
        now = time.time()
        hours = (now - self.last_funding_ts) / 3600
        self.last_funding_ts = now
        paid = 0.0
        for c, p in self.positions.items():
            m = market.get(c)
            if m:
                paid += p["sz"] * m["mark"] * m["funding"] * hours
        self.cash -= paid
        self.funding_paid += paid
        return paid

    def trade(self, coin: str, delta_usd: float, mark: float, sz_decimals: int) -> Fill:
        size = round_size(delta_usd / mark, sz_decimals)
        if size == 0:
            return Fill(coin, 0, mark, 0, error="tamanho abaixo do mínimo")
        px = mark * (1 + self.slippage_bps / 10_000 * (1 if size > 0 else -1))
        fee = abs(size) * px * self.fee_rate
        pos = self.positions.get(coin, {"sz": 0.0, "entry": px})
        old = pos["sz"]
        new = old + size
        realized = 0.0
        if old == 0 or (old > 0) == (size > 0):          # abrir/aumentar
            pos["entry"] = (old * pos["entry"] + size * px) / new if new else px
        else:                                             # reduzir/fechar/inverter
            closed = min(abs(size), abs(old)) * (1 if old > 0 else -1)
            realized = closed * (px - pos["entry"])
            if abs(size) > abs(old):
                pos["entry"] = px
        pos["sz"] = new
        if abs(new) * px < 1e-6:
            self.positions.pop(coin, None)
        else:
            self.positions[coin] = pos
        self.cash += realized - fee
        self.realized += realized
        self.fees_paid += fee
        return Fill(coin, size, px, fee, realized)


class LivePortfolio:
    """Opera na conta real. Usa uma API wallet (agent): pode negociar mas NÃO pode levantar fundos."""

    def __init__(self, address: str, agent_key: str, api_url: str, slippage: float, leverage: int, info):
        import eth_account  # noqa: PLC0415
        from hyperliquid.exchange import Exchange  # noqa: PLC0415
        self.address = address
        self.info = info
        self.slippage = slippage
        self.leverage = leverage
        self.ex = Exchange(eth_account.Account.from_key(agent_key), api_url, account_address=address)
        self._lev_set: set[str] = set()
        self.state: dict = {}

    def refresh(self) -> None:
        self.state = self.info.user_state(self.address)

    def equity(self, _marks=None) -> float:
        return float(self.state.get("marginSummary", {}).get("accountValue") or 0)

    def notionals(self, marks: dict[str, float]) -> dict[str, float]:
        out = {}
        for ap in self.state.get("assetPositions", []):
            p = ap["position"]
            out[p["coin"]] = float(p["szi"]) * marks.get(p["coin"], float(p["entryPx"]))
        return out

    def trade(self, coin: str, delta_usd: float, mark: float, sz_decimals: int, reduce_only: bool = False) -> Fill:
        size = round_size(abs(delta_usd) / mark, sz_decimals)
        is_buy = delta_usd > 0
        if size == 0:
            return Fill(coin, 0, mark, 0, error="tamanho abaixo do mínimo")
        try:
            if coin not in self._lev_set:
                self.ex.update_leverage(self.leverage, coin, is_cross=True)
                self._lev_set.add(coin)
            px = round_price(mark * (1 + self.slippage if is_buy else 1 - self.slippage), sz_decimals)
            res = self.ex.order(coin, is_buy, size, px, {"limit": {"tif": "Ioc"}}, reduce_only=reduce_only)
            st = res["response"]["data"]["statuses"][0]
            if "filled" in st:
                f = st["filled"]
                sz = float(f["totalSz"]) * (1 if is_buy else -1)
                avg = float(f["avgPx"])
                return Fill(coin, sz, avg, abs(sz) * avg * 0.00045)
            return Fill(coin, 0, mark, 0, error=str(st.get("error", st)))
        except Exception as e:  # noqa: BLE001
            return Fill(coin, 0, mark, 0, error=f"{type(e).__name__}: {e}")
