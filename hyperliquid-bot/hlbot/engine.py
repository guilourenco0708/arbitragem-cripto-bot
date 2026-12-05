"""Ciclo principal: escolher traders → ler posições → construir índice → ajustar a carteira."""
from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from .api import HLInfo
from .config import Config
from .index import IndexTarget, TraderState, build_index, plan_orders
from .portfolio import LivePortfolio, PaperPortfolio
from .risk import Risk
from .selection import Trader, select
from .storage import Storage

log = logging.getLogger("engine")


class Engine:
    def __init__(self, cfg: Config, info: HLInfo | None = None):
        self.cfg = cfg
        self.info = info or HLInfo(cfg.api_url)
        self.db = Storage(cfg.db_path)
        self.risk = Risk(cfg.risk)
        if cfg.live:
            self.pf = LivePortfolio(cfg.account_address, cfg.agent_private_key, cfg.api_url,
                                    cfg.execution.slippage, cfg.execution.exchange_leverage, self.info)
        else:
            self.pf = PaperPortfolio(cfg.paper_capital, cfg.execution.taker_fee)
        self.traders: list[Trader] = []
        self.last_select = 0.0
        self.last_target = IndexTarget()
        self.flattened = False
        self.running = True

    # ---------- notificações ----------
    def notify(self, text: str) -> None:
        log.info("ALERTA: %s", text.replace("\n", " | "))
        self.db.event("INFO", text)
        t = self.cfg.telegram
        if t.enabled and t.token and t.chat_id:
            try:
                requests.post(f"https://api.telegram.org/bot{t.token}/sendMessage",
                              json={"chat_id": t.chat_id, "text": text[:4000]}, timeout=10)
            except requests.RequestException as e:
                log.warning("Telegram falhou: %s", e)

    # ---------- passos ----------
    def reselect(self) -> None:
        rows = self.info.leaderboard()
        chosen = select(rows, self.cfg.selection)
        if not chosen:
            log.warning("Nenhum trader passou os filtros; mantenho a seleção anterior")
            return
        old = {t.address for t in self.traders}
        new = {t.address for t in chosen}
        self.traders, self.last_select = chosen, time.time()
        self.db.traders(chosen)
        lines = [f"{t.short}  ROI 30d {t.roi_month*100:+.1f}%  capital {t.account_value/1e3:,.0f}k  peso {t.weight*100:.0f}%"
                 for t in chosen]
        self.notify(f"🏆 {len(chosen)} traders escolhidos de {len(rows)} ({len(new - old)} novos)\n" + "\n".join(lines))

    def trader_states(self, marks: dict[str, float]) -> list[TraderState]:
        def get(t: Trader):
            try:
                return TraderState.from_clearinghouse(t.address, t.weight, self.info.user_state(t.address), marks)
            except Exception as e:  # noqa: BLE001
                log.warning("Não consegui ler %s: %s", t.short, e)
                return None
        with ThreadPoolExecutor(max_workers=6) as pool:
            states = [s for s in pool.map(get, self.traders) if s]
        ok = [s for s in states if s.leverage <= self.cfg.selection.max_trader_leverage and s.equity > 0]
        if len(ok) < len(states):
            log.info("%d trader(s) ignorados por alavancagem excessiva", len(states) - len(ok))
        return ok

    def close_all(self, marks, market, why: str) -> None:
        for coin, notional in self.pf.notionals(marks).items():
            if abs(notional) < 1:
                continue
            kw = {"reduce_only": True} if self.cfg.live else {}
            f = self.pf.trade(coin, -notional, marks[coin], market[coin]["szDecimals"], **kw)
            self.db.fill(self.cfg.mode, f, f"fechar tudo: {why}")
        self.notify(f"🛑 Bot parado e posições fechadas: {why}")

    def step(self) -> None:
        market = self.info.market()
        marks = {c: m["mark"] for c, m in market.items()}
        if self.cfg.live:
            self.pf.refresh()
        else:
            self.pf.apply_funding(market)
        equity = self.pf.equity(marks)

        stop = self.risk.check(equity)
        if stop:
            if not self.flattened:
                self.close_all(marks, market, stop)
                self.flattened = True
            log.warning("Parado: %s (capital %.2f)", stop, equity)
            return

        if not self.traders or time.time() - self.last_select > self.cfg.selection.reselect_hours * 3600:
            self.reselect()
        if not self.traders:
            return

        states = self.trader_states(marks)
        target = build_index(states, self.cfg.index, tradable=set(market))
        self.last_target = target
        ex = self.cfg.execution
        current = self.pf.notionals(marks)
        for o in plan_orders(target, equity, current, ex.min_trade_usd, ex.rebalance_threshold):
            kw = {}
            if self.cfg.live:
                kw["reduce_only"] = o.reason in ("reduzir", "fechar: os traders saíram")
            f = self.pf.trade(o.coin, o.delta_usd, marks[o.coin], market[o.coin]["szDecimals"], **kw)
            self.db.fill(self.cfg.mode, f, o.reason)
            if f.ok:
                log.info("%s %s: %+.4f @ %.6g (%s) taxa %.3f", "COMPRA" if f.size > 0 else "VENDA", o.coin,
                         f.size, f.price, o.reason, f.fee)
            else:
                log.warning("Ordem %s falhou: %s", o.coin, f.error)
        if self.cfg.live:
            self.pf.refresh()
        equity = self.pf.equity(marks)
        gross = sum(abs(v) for v in self.pf.notionals(marks).values()) / equity if equity else 0
        self.db.equity(equity, gross)
        top = sorted(target.leverage.items(), key=lambda kv: -abs(kv[1]))[:6]
        log.info("Capital %.2f | alavancagem %.2fx | %d traders | índice: %s", equity, gross, len(states),
                 ", ".join(f"{c} {v:+.2f}x" for c, v in top) or "vazio (sem consenso)")

    def run(self) -> None:
        mode = "LIVE (dinheiro real)" if self.cfg.live else "PAPER (simulado)"
        self.notify(f"🤖 Copy-index Hyperliquid iniciado em modo {mode}")
        while self.running:
            t = time.time()
            try:
                self.step()
            except Exception as e:  # noqa: BLE001
                log.exception("Erro no ciclo: %s", e)
                self.db.event("ERROR", str(e))
            time.sleep(max(1.0, self.cfg.execution.rebalance_seconds - (time.time() - t)))
