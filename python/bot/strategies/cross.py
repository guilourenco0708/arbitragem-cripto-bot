"""Arbitragem entre exchanges (spatial): comprar onde está barato e vender onde está caro, em simultâneo.

Não há transferências entre exchanges em cada trade: o bot mantém inventário (base e quote)
nas duas exchanges e compra numa / vende na outra ao mesmo tempo. O inventário vai-se
deslocando e a própria estratégia passa a operar no sentido contrário quando o spread inverte.
"""
from __future__ import annotations

from dataclasses import dataclass

from ..exchanges import Book
from ..orderbook import fill_by_base, depth_base

SIZE_STEPS = (1.0, 0.75, 0.5, 0.35, 0.2, 0.1)


@dataclass
class CrossOpp:
    symbol: str
    buy_ex: str
    sell_ex: str
    amount: float          # base
    buy_quote: float       # quote gasta na compra
    sell_quote: float      # quote recebida na venda (bruta)
    profit_quote: float    # lucro líquido após taxas (em quote)
    profit_pct: float
    buy_limit: float       # pior preço tocado no livro de compra
    sell_limit: float      # pior preço tocado no livro de venda

    def describe(self) -> str:
        return (f"{self.symbol}: comprar {self.amount:.6g} em {self.buy_ex} @~{self.buy_quote / self.amount:.6g}, "
                f"vender em {self.sell_ex} @~{self.sell_quote / self.amount:.6g} → "
                f"{self.profit_quote:+.4f} ({self.profit_pct:+.3f}%)")


def evaluate_cross(symbol: str, buy_ex: str, sell_ex: str, buy_book: Book, sell_book: Book,
                   buy_fee: float, sell_fee: float, quote_available: float, base_available: float,
                   max_trade_quote: float, min_trade_quote: float) -> CrossOpp | None:
    """Devolve a melhor oportunidade (maior lucro absoluto) ou None. Função pura, testável."""
    if not buy_book.asks or not sell_book.bids:
        return None
    ask, bid = buy_book.best_ask, sell_book.best_bid
    # filtro rápido: mesmo no topo do livro o spread tem de pagar as taxas
    if bid * (1 - sell_fee) <= ask * (1 + buy_fee):
        return None

    max_base = min(
        quote_available / ask,
        base_available,
        max_trade_quote / ask,
        depth_base(buy_book.asks),
        depth_base(sell_book.bids),
    )
    if max_base * ask < min_trade_quote:
        return None

    best: CrossOpp | None = None
    for step in SIZE_STEPS:
        amount = max_base * step
        if amount * ask < min_trade_quote:
            break
        buy = fill_by_base(buy_book.asks, amount)
        sell = fill_by_base(sell_book.bids, amount)
        if buy.base < amount * 0.999 or sell.base < amount * 0.999:
            continue
        if buy.quote > quote_available:
            continue
        # compra: a taxa costuma ser descontada na base; venda: na quote
        fee_on_buy = amount * buy_fee * buy.avg_price
        profit = sell.quote * (1 - sell_fee) - buy.quote - fee_on_buy
        pct = profit / buy.quote * 100
        if best is None or profit > best.profit_quote:
            best = CrossOpp(symbol, buy_ex, sell_ex, amount, buy.quote, sell.quote,
                            profit, pct, buy.worst_price, sell.worst_price)
    return best
