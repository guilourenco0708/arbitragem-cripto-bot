"""Escolha dos melhores traders da leaderboard: filtros + pontuação por posição relativa (rank)."""
from __future__ import annotations

from dataclasses import dataclass

from .config import SelectionCfg


@dataclass
class Trader:
    address: str
    account_value: float
    roi_day: float
    roi_week: float
    roi_month: float
    roi_all: float
    pnl_month: float
    pnl_all: float
    vlm_month: float
    name: str = ""
    score: float = 0.0
    weight: float = 0.0

    @property
    def short(self) -> str:
        return self.name or f"{self.address[:6]}…{self.address[-4:]}"


def parse_row(row: dict) -> Trader | None:
    try:
        perf = {w: p for w, p in row["windowPerformances"]}
        f = lambda w, k: float((perf.get(w) or {}).get(k) or 0)  # noqa: E731
        return Trader(row["ethAddress"].lower(), float(row["accountValue"]),
                      f("day", "roi"), f("week", "roi"), f("month", "roi"), f("allTime", "roi"),
                      f("month", "pnl"), f("allTime", "pnl"), f("month", "vlm"), row.get("displayName") or "")
    except (KeyError, TypeError, ValueError):
        return None


def _ranks(values: list[float]) -> list[float]:
    """0..1, maior valor = 1."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    for r, i in enumerate(order):
        out[i] = r / max(1, len(values) - 1)
    return out


def select(rows: list[dict], cfg: SelectionCfg) -> list[Trader]:
    exclude = {a.lower() for a in cfg.exclude}
    include = {a.lower() for a in cfg.include}
    traders = [t for t in (parse_row(r) for r in rows) if t]
    pool = [t for t in traders if t.address not in exclude and (
        t.address in include or (
            t.account_value >= cfg.min_account_value
            and cfg.min_month_roi <= t.roi_month <= cfg.max_month_roi
            and t.vlm_month >= cfg.min_month_volume
            and (not cfg.require_positive_all_time or t.pnl_all > 0)))]
    if not pool:
        return []
    r_month = _ranks([t.roi_month for t in pool])
    r_all = _ranks([t.roi_all for t in pool])
    r_week = _ranks([t.roi_week for t in pool])
    r_size = _ranks([t.account_value for t in pool])
    for i, t in enumerate(pool):
        consistent = sum(x > 0 for x in (t.roi_day, t.roi_week, t.roi_month, t.roi_all)) / 4
        t.score = 0.35 * r_month[i] + 0.25 * r_all[i] + 0.15 * r_week[i] + 0.10 * r_size[i] + 0.15 * consistent
        if t.address in include:
            t.score += 1.0  # garante que entra
    chosen = sorted(pool, key=lambda t: t.score, reverse=True)[: cfg.top_n]
    total = sum(t.score for t in chosen) or 1
    for t in chosen:
        t.weight = t.score / total if cfg.weighting == "score" else 1 / len(chosen)
    return chosen
