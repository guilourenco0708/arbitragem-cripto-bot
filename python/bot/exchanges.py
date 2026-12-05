"""Camada sobre o ccxt: mercados, livros de ofertas, taxas, saldos e ordens (reais ou simuladas)."""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import ccxt.async_support as ccxt

from .config import ExchangeCfg
from .orderbook import fill_by_base, fill_by_quote

log = logging.getLogger("exchange")


@dataclass
class Book:
    symbol: str
    bids: list
    asks: list
    ts_ms: float  # momento em que recebemos o livro (relógio local)

    @property
    def age_ms(self) -> float:
        return time.time() * 1000 - self.ts_ms

    @property
    def best_bid(self) -> float:
        return float(self.bids[0][0]) if self.bids else 0.0

    @property
    def best_ask(self) -> float:
        return float(self.asks[0][0]) if self.asks else 0.0


@dataclass
class OrderResult:
    exchange: str
    symbol: str
    side: str
    requested: float
    filled: float = 0.0      # base executada
    cost: float = 0.0        # quote executada
    fee_quote: float = 0.0   # taxa estimada em quote
    order_id: str = ""
    error: str = ""
    raw: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.error and self.filled > 0

    @property
    def avg_price(self) -> float:
        return self.cost / self.filled if self.filled else 0.0


class Exchange:
    def __init__(self, cfg: ExchangeCfg, live: bool, depth: int):
        self.cfg = cfg
        self.id = cfg.id
        self.live = live
        self.depth = depth
        klass = getattr(ccxt, cfg.id)
        params = {"enableRateLimit": True, "timeout": 10_000, "options": cfg.options}
        if live:
            params.update(apiKey=cfg.api_key, secret=cfg.secret)
            if cfg.password:
                params["password"] = cfg.password
        self.api: ccxt.Exchange = klass(params)
        self.markets: dict = {}
        self.paper_balance: dict[str, float] = dict(cfg.paper_balances)
        self.cooldown_until = 0.0
        self.error_count = 0

    # ---------- ciclo de vida ----------
    async def connect(self, retries: int = 5) -> None:
        for attempt in range(1, retries + 1):
            try:
                self.markets = await self.api.load_markets()
                log.info("%s: %d mercados carregados", self.id, len(self.markets))
                return
            except Exception as e:  # noqa: BLE001
                wait = min(60, 2 ** attempt)
                log.warning("%s: falha ao carregar mercados (%s), nova tentativa em %ss", self.id, e, wait)
                await asyncio.sleep(wait)
        raise RuntimeError(f"Não foi possível ligar a {self.id}")

    async def close(self) -> None:
        try:
            await self.api.close()
        except Exception:  # noqa: BLE001
            pass

    # ---------- saúde ----------
    @property
    def available(self) -> bool:
        return time.time() >= self.cooldown_until

    def mark_error(self, cooldown_s: int, err: Exception | str) -> None:
        self.error_count += 1
        if self.error_count >= 3:
            self.cooldown_until = time.time() + cooldown_s
            log.warning("%s em pausa %ss após erros repetidos: %s", self.id, cooldown_s, err)
            self.error_count = 0

    def mark_ok(self) -> None:
        self.error_count = 0

    # ---------- dados de mercado ----------
    def has(self, symbol: str) -> bool:
        m = self.markets.get(symbol)
        return bool(m and m.get("active", True) is not False and m.get("spot", True))

    def taker_fee(self, symbol: str) -> float:
        if self.cfg.taker_fee is not None:
            return float(self.cfg.taker_fee)
        m = self.markets.get(symbol, {})
        return float(m.get("taker") or 0.002)

    def min_amount(self, symbol: str) -> float:
        lim = self.markets.get(symbol, {}).get("limits", {})
        return float((lim.get("amount") or {}).get("min") or 0)

    def min_cost(self, symbol: str) -> float:
        lim = self.markets.get(symbol, {}).get("limits", {})
        return float((lim.get("cost") or {}).get("min") or 0)

    def amount_to_precision(self, symbol: str, amount: float) -> float:
        try:
            return float(self.api.amount_to_precision(symbol, amount))
        except Exception:  # noqa: BLE001
            return 0.0

    async def order_book(self, symbol: str) -> Book:
        ob = await self.api.fetch_order_book(symbol, self.depth)
        return Book(symbol, ob["bids"], ob["asks"], time.time() * 1000)

    async def tickers(self, symbols: list[str] | None = None) -> dict:
        if not self.api.has.get("fetchTickers"):
            return {}
        return await self.api.fetch_tickers(symbols)

    # ---------- saldos ----------
    async def balances(self) -> dict[str, float]:
        if not self.live:
            return dict(self.paper_balance)
        bal = await self.api.fetch_balance()
        return {k: float(v) for k, v in (bal.get("free") or {}).items() if v}

    # ---------- ordens ----------
    async def execute(self, symbol: str, side: str, amount: float,
                      limit_price: float | None = None, quote_amount: float | None = None) -> OrderResult:
        """Executa uma ordem taker. `amount` em base; para compras pode dar `quote_amount`."""
        if self.live:
            return await self._execute_live(symbol, side, amount, limit_price)
        return await self._execute_paper(symbol, side, amount, quote_amount)

    async def _execute_live(self, symbol: str, side: str, amount: float, limit_price: float | None) -> OrderResult:
        amount = self.amount_to_precision(symbol, amount)
        res = OrderResult(self.id, symbol, side, amount)
        if amount <= 0:
            res.error = "quantidade abaixo da precisão"
            return res
        try:
            if limit_price and self.api.has.get("createOrder") and not self.cfg.options.get("market_only"):
                price = float(self.api.price_to_precision(symbol, limit_price))
                order = await self.api.create_order(symbol, "limit", side, amount, price, {"timeInForce": "IOC"})
            else:
                order = await self.api.create_order(symbol, "market", side, amount)
            res.order_id = str(order.get("id", ""))
            if order.get("filled") is None and res.order_id:
                await asyncio.sleep(0.3)
                order = await self.api.fetch_order(res.order_id, symbol)
            res.filled = float(order.get("filled") or 0)
            res.cost = float(order.get("cost") or (res.filled * float(order.get("average") or order.get("price") or 0)))
            res.fee_quote = res.cost * self.taker_fee(symbol)
            res.raw = order
            # cancela resto (IOC normalmente já o faz; algumas exchanges ignoram)
            if order.get("status") == "open" and res.order_id:
                try:
                    await self.api.cancel_order(res.order_id, symbol)
                except Exception:  # noqa: BLE001
                    pass
        except Exception as e:  # noqa: BLE001
            res.error = f"{type(e).__name__}: {e}"
        return res

    async def _execute_paper(self, symbol: str, side: str, amount: float, quote_amount: float | None) -> OrderResult:
        """Simula a ordem contra o livro de ofertas real mais recente."""
        res = OrderResult(self.id, symbol, side, amount)
        base, quote = symbol.split("/")
        quote = quote.split(":")[0]
        fee = self.taker_fee(symbol)
        try:
            book = await self.order_book(symbol)
        except Exception as e:  # noqa: BLE001
            res.error = f"livro indisponível: {e}"
            return res
        bal = self.paper_balance
        if side == "buy":
            fill = fill_by_quote(book.asks, quote_amount) if quote_amount else fill_by_base(book.asks, amount)
            if fill.quote > bal.get(quote, 0) + 1e-12:
                res.error = f"saldo insuficiente de {quote}"
                return res
            bal[quote] = bal.get(quote, 0) - fill.quote
            bal[base] = bal.get(base, 0) + fill.base * (1 - fee)
        else:
            if amount > bal.get(base, 0) + 1e-12:
                res.error = f"saldo insuficiente de {base}"
                return res
            fill = fill_by_base(book.bids, amount)
            bal[base] = bal.get(base, 0) - fill.base
            bal[quote] = bal.get(quote, 0) + fill.quote * (1 - fee)
        res.filled, res.cost = fill.base, fill.quote
        res.fee_quote = fill.quote * fee
        res.order_id = f"paper-{int(time.time() * 1000)}"
        if res.filled <= 0:
            res.error = "sem liquidez"
        return res
