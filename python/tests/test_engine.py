"""Teste ponta-a-ponta do motor em modo paper com exchanges falsas (sem rede)."""
import asyncio

from bot.config import Config, CrossCfg, ExchangeCfg, RiskCfg, TelegramCfg, TriangularCfg
from bot.engine import Engine


class FakeApi:
    def __init__(self, books):
        self.books = books
        self.has = {"fetchTickers": True}
        self.markets = {s: {"spot": True, "active": True, "taker": 0.001,
                            "limits": {"amount": {"min": 0}, "cost": {"min": 0}}} for s in books}

    async def load_markets(self):
        return self.markets

    async def fetch_order_book(self, symbol, limit=None):
        return self.books[symbol]

    async def fetch_tickers(self, symbols=None):
        return {s: {"bid": b["bids"][0][0], "ask": b["asks"][0][0], "quoteVolume": 1e9}
                for s, b in self.books.items()}

    def amount_to_precision(self, symbol, amount):
        return f"{amount:.6f}"

    async def close(self):
        pass


def make_engine(tmp_path, books_a, books_b):
    cfg = Config(mode="paper", db_path=str(tmp_path / "db.sqlite"), status_port=0,
                 exchanges=[ExchangeCfg("binance", paper_balances={"USDT": 1000, "BTC": 0.05}),
                            ExchangeCfg("kraken", paper_balances={"USDT": 1000, "BTC": 0.05})],
                 cross=CrossCfg(symbols=["BTC/USDT"], min_profit_pct=0.1, max_trade_quote=500),
                 triangular=TriangularCfg(enabled=True, exchanges=["binance"], min_quote_volume_24h=0,
                                          min_profit_pct=0.1, every_n_loops=1),
                 risk=RiskCfg(kill_switch_file=str(tmp_path / "STOP")), telegram=TelegramCfg())
    eng = Engine(cfg)
    eng.exchanges["binance"].api = FakeApi(books_a)
    eng.exchanges["kraken"].api = FakeApi(books_b)
    return eng


def test_engine_cross_paper(tmp_path):
    a = {"BTC/USDT": {"bids": [[49900, 2]], "asks": [[50000, 2]]}}
    b = {"BTC/USDT": {"bids": [[50500, 2]], "asks": [[50600, 2]]}}
    eng = make_engine(tmp_path, a, b)
    eng.cfg.triangular.enabled = False

    async def go():
        await eng.start()
        await eng.iteration()
        await eng.stop()
    asyncio.run(go())
    s = eng.db.stats()
    assert s["trades"] == 1 and s["realized_pnl"] > 0
    # compra em binance (gasta USDT), venda em kraken (gasta BTC)
    assert eng.balances["binance"]["USDT"] < 1000 and eng.balances["kraken"]["USDT"] > 1000


def test_engine_triangular_paper(tmp_path):
    a = {"BTC/USDT": {"bids": [[50000, 1]], "asks": [[50000, 1]]},
         "ETH/BTC": {"bids": [[0.05, 100]], "asks": [[0.05, 100]]},
         "ETH/USDT": {"bids": [[2550, 100]], "asks": [[2551, 100]]}}
    eng = make_engine(tmp_path, a, {"BTC/USDT": a["BTC/USDT"]})
    eng.cfg.cross.enabled = False

    async def go():
        await eng.start()
        await eng.iteration()
        await eng.stop()
    asyncio.run(go())
    s = eng.db.stats()
    assert s["by_kind"]["triangular"]["trades"] == 1
    assert s["realized_pnl"] > 0
    assert eng.balances["binance"]["USDT"] > 1000
