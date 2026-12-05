"""Arbitragem triangular dentro de uma exchange: S → A → B → S (ex.: USDT → BTC → ETH → USDT)."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..exchanges import Book
from ..orderbook import fill_by_base, fill_by_quote


@dataclass(frozen=True)
class Leg:
    symbol: str
    side: str      # buy: gasta quote, recebe base | sell: gasta base, recebe quote
    src: str       # moeda que entra
    dst: str       # moeda que sai


@dataclass
class TriOpp:
    exchange: str
    legs: tuple[Leg, ...]
    start: str
    start_amount: float
    end_amount: float
    limits: list[float] = field(default_factory=list)

    @property
    def profit(self) -> float:
        return self.end_amount - self.start_amount

    @property
    def profit_pct(self) -> float:
        return self.profit / self.start_amount * 100 if self.start_amount else 0.0

    def path(self) -> str:
        return " → ".join([self.legs[0].src] + [l.dst for l in self.legs])

    def describe(self) -> str:
        return (f"[{self.exchange}] {self.path()} com {self.start_amount:.4f} {self.start} → "
                f"{self.end_amount:.4f} ({self.profit:+.4f}, {self.profit_pct:+.3f}%)")


def _leg(markets: dict, src: str, dst: str) -> Leg | None:
    if f"{dst}/{src}" in markets:
        return Leg(f"{dst}/{src}", "buy", src, dst)
    if f"{src}/{dst}" in markets:
        return Leg(f"{src}/{dst}", "sell", src, dst)
    return None


def find_cycles(markets: dict, start: str) -> list[tuple[Leg, Leg, Leg]]:
    """Enumera todos os ciclos de 3 pernas que começam e acabam em `start`."""
    neighbours: dict[str, set[str]] = {}
    for sym in markets:
        if "/" not in sym or ":" in sym:
            continue
        b, q = sym.split("/")
        neighbours.setdefault(b, set()).add(q)
        neighbours.setdefault(q, set()).add(b)
    cycles = []
    for a in neighbours.get(start, ()):  # noqa: B007
        for b in neighbours.get(a, ()):
            if b in (start, a) or start not in neighbours.get(b, ()):
                continue
            legs = (_leg(markets, start, a), _leg(markets, a, b), _leg(markets, b, start))
            if all(legs):
                cycles.append(legs)  # type: ignore[arg-type]
    return cycles


def quick_rate(cycle: tuple[Leg, ...], tickers: dict, fees: dict[str, float]) -> float:
    """Taxa de retorno usando só o topo do livro (bid/ask dos tickers). 1.0 = empate."""
    rate = 1.0
    for leg in cycle:
        t = tickers.get(leg.symbol) or {}
        bid, ask = t.get("bid"), t.get("ask")
        if not bid or not ask:
            return 0.0
        fee = fees.get(leg.symbol, 0.002)
        rate *= (1 / ask if leg.side == "buy" else bid) * (1 - fee)
    return rate


def simulate_cycle(exchange: str, cycle: tuple[Leg, ...], books: dict[str, Book],
                   fees: dict[str, float], start_amount: float) -> TriOpp | None:
    """Simula o ciclo com a profundidade real dos livros. None se faltar liquidez."""
    amount = start_amount
    limits = []
    for leg in cycle:
        book = books.get(leg.symbol)
        if book is None:
            return None
        fee = fees.get(leg.symbol, 0.002)
        if leg.side == "buy":
            fill = fill_by_quote(book.asks, amount)
            if fill.quote < amount * 0.999:
                return None
            amount = fill.base * (1 - fee)
        else:
            fill = fill_by_base(book.bids, amount)
            if fill.base < amount * 0.999:
                return None
            amount = fill.quote * (1 - fee)
        limits.append(fill.worst_price)
    return TriOpp(exchange, tuple(cycle), cycle[0].src, start_amount, amount, limits)


def best_size(exchange: str, cycle: tuple[Leg, ...], books: dict[str, Book], fees: dict[str, float],
              max_amount: float, min_amount: float) -> TriOpp | None:
    best = None
    for step in (1.0, 0.7, 0.5, 0.3, 0.15):
        amt = max_amount * step
        if amt < min_amount:
            break
        opp = simulate_cycle(exchange, cycle, books, fees, amt)
        if opp and (best is None or opp.profit > best.profit):
            best = opp
    return best
