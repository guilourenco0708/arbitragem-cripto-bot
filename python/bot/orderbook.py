"""Cálculos de preço médio (VWAP) a partir da profundidade do livro de ofertas.

O lucro real de uma arbitragem depende da liquidez: o melhor bid/ask raramente
tem volume suficiente, por isso simulamos o preenchimento nível a nível.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

Level = Sequence[float]  # [price, amount, ...]


@dataclass
class Fill:
    base: float        # quantidade da moeda base preenchida
    quote: float       # quantidade da moeda de cotação (gasta ou recebida)
    worst_price: float  # último nível tocado (útil como preço-limite de uma ordem IOC)

    @property
    def avg_price(self) -> float:
        return self.quote / self.base if self.base else 0.0


def fill_by_base(levels: Sequence[Level], base_amount: float) -> Fill:
    """Consome `base_amount` da moeda base percorrendo os níveis (asks para comprar, bids para vender)."""
    remaining, quote, worst = base_amount, 0.0, 0.0
    for lvl in levels:
        price, amount = float(lvl[0]), float(lvl[1])
        if remaining <= 0:
            break
        take = min(amount, remaining)
        quote += take * price
        remaining -= take
        worst = price
    return Fill(base=base_amount - max(remaining, 0.0), quote=quote, worst_price=worst)


def fill_by_quote(levels: Sequence[Level], quote_amount: float) -> Fill:
    """Gasta `quote_amount` da moeda de cotação a comprar base percorrendo os asks."""
    remaining, base, worst = quote_amount, 0.0, 0.0
    for lvl in levels:
        price, amount = float(lvl[0]), float(lvl[1])
        if remaining <= 0:
            break
        cost = amount * price
        if cost <= remaining:
            base += amount
            remaining -= cost
        else:
            base += remaining / price
            remaining = 0.0
        worst = price
    return Fill(base=base, quote=quote_amount - max(remaining, 0.0), worst_price=worst)


def depth_base(levels: Sequence[Level]) -> float:
    return sum(float(l[1]) for l in levels)
