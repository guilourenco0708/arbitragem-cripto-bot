import asyncio
import time

from bot.config import RiskCfg
from bot.exchanges import Book
from bot.orderbook import fill_by_base, fill_by_quote
from bot.risk import RiskManager
from bot.strategies.cross import evaluate_cross
from bot.strategies.triangular import find_cycles, quick_rate, simulate_cycle


def book(bids, asks):
    return Book("X/USDT", bids, asks, time.time() * 1000)


def test_fill_by_base_walks_levels():
    f = fill_by_base([[100, 1], [101, 1]], 1.5)
    assert f.base == 1.5 and abs(f.quote - 150.5) < 1e-9 and f.worst_price == 101


def test_fill_by_quote():
    f = fill_by_quote([[100, 1], [200, 1]], 200)
    assert abs(f.base - 1.5) < 1e-9


def test_cross_profitable():
    buy = book([[99, 5]], [[100, 5]])
    sell = book([[101, 5]], [[102, 5]])
    opp = evaluate_cross("X/USDT", "a", "b", buy, sell, 0.001, 0.001, 10_000, 10, 1000, 10)
    assert opp and opp.profit_quote > 0 and opp.amount <= 10


def test_cross_rejects_when_fees_eat_spread():
    buy = book([[99, 5]], [[100, 5]])
    sell = book([[100.1, 5]], [[101, 5]])
    assert evaluate_cross("X/USDT", "a", "b", buy, sell, 0.001, 0.001, 10_000, 10, 1000, 10) is None


def test_cross_respects_balance():
    buy = book([[99, 50]], [[100, 50]])
    sell = book([[103, 50]], [[104, 50]])
    opp = evaluate_cross("X/USDT", "a", "b", buy, sell, 0.001, 0.001, 300, 10, 1000, 10)
    assert opp.buy_quote <= 300


def test_triangular_cycles_and_sim():
    markets = {"BTC/USDT": {}, "ETH/USDT": {}, "ETH/BTC": {}}
    cycles = find_cycles(markets, "USDT")
    assert len(cycles) == 2
    books = {"BTC/USDT": Book("BTC/USDT", [[50000, 1]], [[50000, 1]], 0),
             "ETH/BTC": Book("ETH/BTC", [[0.05, 100]], [[0.05, 100]], 0),
             "ETH/USDT": Book("ETH/USDT", [[2600, 100]], [[2600, 100]], 0)}
    fees = {s: 0.001 for s in books}
    results = [simulate_cycle("x", cy, books, fees, 1000) for cy in cycles]
    best = max(results, key=lambda o: o.profit)
    assert best.path() == "USDT → BTC → ETH → USDT" and best.profit_pct > 3
    tick = {s: {"bid": b.best_bid, "ask": b.best_ask} for s, b in books.items()}
    assert quick_rate(best.legs, tick, fees) > 1.03


def test_risk_daily_loss_and_killswitch(tmp_path):
    r = RiskManager(RiskCfg(max_daily_loss_quote=10, kill_switch_file=str(tmp_path / "STOP")))
    assert r.can_trade()[0]
    r.record(-11, True)
    assert not r.can_trade()[0]
    r2 = RiskManager(RiskCfg(kill_switch_file=str(tmp_path / "STOP")))
    (tmp_path / "STOP").write_text("")
    assert not r2.can_trade()[0]


def test_risk_pause_after_failures(tmp_path):
    r = RiskManager(RiskCfg(max_consecutive_failures=2, kill_switch_file=str(tmp_path / "S")))
    r.record(0, False); r.record(0, False)
    assert not r.can_trade()[0]
