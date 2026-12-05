import time

from hlbot.config import IndexCfg, RiskCfg, SelectionCfg
from hlbot.index import IndexTarget, TraderState, build_index, plan_orders
from hlbot.portfolio import PaperPortfolio, round_price
from hlbot.risk import Risk
from hlbot.selection import select


def row(addr, av, month, allt, week=0.02, day=0.0, vlm=5e6, pnl_all=1e5):
    p = lambda roi, pnl=0: {"roi": str(roi), "pnl": str(pnl), "vlm": str(vlm)}  # noqa: E731
    return {"ethAddress": addr, "accountValue": str(av), "displayName": None,
            "windowPerformances": [["day", p(day)], ["week", p(week)], ["month", p(month)], ["allTime", p(allt, pnl_all)]]}


def test_selection_filters_and_ranks():
    rows = [row("0xa", 1e6, 0.30, 2.0), row("0xb", 2e5, 0.10, 0.5), row("0xc", 1e4, 0.9, 5.0),  # c: capital pequeno
            row("0xd", 1e6, 9.0, 9.0), row("0xe", 1e6, 0.2, 1.0, pnl_all=-5), row("0xf", 5e5, -0.1, 1.0)]
    chosen = select(rows, SelectionCfg(top_n=5))
    assert [t.address for t in chosen] == ["0xa", "0xb"]
    assert abs(sum(t.weight for t in chosen) - 1) < 1e-9 and chosen[0].weight > chosen[1].weight


def test_selection_include_exclude():
    rows = [row("0xa", 1e6, 0.30, 2.0), row("0xc", 1e4, 0.9, 5.0)]
    chosen = select(rows, SelectionCfg(include=["0xC"], exclude=["0xa"]))
    assert [t.address for t in chosen] == ["0xc"]


def state(equity, positions):
    return {"marginSummary": {"accountValue": str(equity)},
            "assetPositions": [{"position": {"coin": c, "szi": str(s), "entryPx": "1"}} for c, s in positions]}


def test_index_consensus_and_caps():
    marks = {"BTC": 100_000, "ETH": 4000, "DOGE": 0.2}
    s = [TraderState.from_clearinghouse("a", 1, state(100_000, [("BTC", 1), ("DOGE", 100_000)]), marks),   # BTC 1x long
         TraderState.from_clearinghouse("b", 1, state(200_000, [("BTC", 2), ("ETH", -25)]), marks),        # BTC 1x, ETH -0.5x
         TraderState.from_clearinghouse("c", 1, state(50_000, [("BTC", 0.25)]), marks)]                    # BTC 0.5x
    t = build_index(s, IndexCfg(min_agree=2, max_coin_leverage=0.8))
    assert t.agree["BTC"] == (3, 0)
    assert t.leverage["BTC"] == 0.8            # média 0.833 limitada a 0.8
    assert "ETH" not in t.leverage and "DOGE" not in t.leverage   # só 1 trader cada
    t2 = build_index(s, IndexCfg(min_agree=1, max_total_leverage=0.5, max_coin_leverage=5))
    assert abs(t2.gross - 0.5) < 1e-9


def test_plan_orders():
    t = IndexTarget(leverage={"BTC": 0.5, "ETH": -0.2})
    orders = plan_orders(t, 1000, {"BTC": 480, "SOL": 100}, 12, 0.15)
    by = {o.coin: o for o in orders}
    assert "BTC" not in by                      # diferença pequena, não mexe
    assert by["SOL"].delta_usd == -100 and "fechar" in by["SOL"].reason
    assert by["ETH"].delta_usd == -200
    assert orders[0].coin == "SOL"              # reduzir primeiro


def test_paper_portfolio_accounting():
    pf = PaperPortfolio(1000, fee_rate=0.0, slippage_bps=0)
    pf.trade("BTC", 500, 100_000, 5)            # long 0.005
    assert abs(pf.equity({"BTC": 110_000}) - 1050) < 1e-6
    pf.trade("BTC", -1100, 110_000, 5)          # fecha e inverte para short 0.005
    assert abs(pf.realized - 50) < 1e-6 and pf.positions["BTC"]["sz"] < 0
    assert abs(pf.equity({"BTC": 100_000}) - 1100) < 1e-6
    pf.last_funding_ts = time.time() - 3600
    paid = pf.apply_funding({"BTC": {"mark": 100_000, "funding": 0.0001}})
    assert paid < 0                             # short recebe funding positivo


def test_round_price():
    assert round_price(65432.123, 5) == 65432.0
    assert round_price(0.1234567, 0) == 0.12346


def test_risk_drawdown(tmp_path):
    r = Risk(RiskCfg(max_drawdown_pct=10, max_daily_loss_usd=1e9, kill_switch_file=str(tmp_path / "S")))
    assert r.check(1000) == "" and r.check(1200) == ""
    assert "queda" in r.check(1070)
