"""Ciclo completo em modo paper com uma API falsa (sem rede)."""
from hlbot.config import Config, RiskCfg, SelectionCfg
from hlbot.engine import Engine
from tests.test_hlbot import row, state


class FakeInfo:
    def __init__(self):
        self.marks = {"BTC": 100_000.0, "ETH": 4000.0, "SOL": 200.0}
        self.positions = {"0xa": [("BTC", 1), ("ETH", -10)], "0xb": [("BTC", 1.5), ("ETH", -20)], "0xc": [("SOL", 100)]}

    def leaderboard(self):
        return [row(a, 200_000, 0.2 + i / 10, 1.0) for i, a in enumerate(self.positions)]

    def market(self):
        return {c: {"mark": m, "funding": 0.00001, "szDecimals": 4, "maxLeverage": 20, "volume": 1e9} for c, m in self.marks.items()}

    def user_state(self, a):
        return state(200_000, self.positions[a])


def test_engine_follows_consensus(tmp_path):
    cfg = Config(db_path=str(tmp_path / "db"), selection=SelectionCfg(top_n=3), risk=RiskCfg(kill_switch_file=str(tmp_path / "S")))
    info = FakeInfo()
    eng = Engine(cfg, info=info)
    eng.step()
    pos = eng.pf.positions
    assert pos["BTC"]["sz"] > 0 and pos["ETH"]["sz"] < 0 and "SOL" not in pos   # SOL só tem 1 trader
    # os traders fecham BTC → o bot fecha também
    info.positions = {"0xa": [("ETH", -10)], "0xb": [("ETH", -20)], "0xc": []}
    eng.step()
    assert "BTC" not in eng.pf.positions and eng.pf.positions["ETH"]["sz"] < 0


def test_engine_stops_on_drawdown(tmp_path):
    cfg = Config(db_path=str(tmp_path / "db"), risk=RiskCfg(max_drawdown_pct=5, kill_switch_file=str(tmp_path / "S")))
    info = FakeInfo()
    eng = Engine(cfg, info=info)
    eng.step()
    info.marks["BTC"] *= 0.5            # crash
    eng.step()
    assert eng.flattened and not eng.pf.positions
