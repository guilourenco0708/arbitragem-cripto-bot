"""Motor principal: ciclo de procura/execução, tarefas periódicas, auto-recuperação e endpoint de estado."""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime, timezone
from itertools import permutations

from aiohttp import web

from .config import Config
from .exchanges import Exchange, OrderResult
from .notifier import Notifier
from .orderbook import fill_by_quote
from .risk import RiskManager
from .storage import Storage
from .strategies.cross import CrossOpp, evaluate_cross
from .strategies.triangular import Leg, TriOpp, _leg, best_size, find_cycles, quick_rate

log = logging.getLogger("engine")


def split(symbol: str) -> tuple[str, str]:
    base, quote = symbol.split("/")
    return base, quote.split(":")[0]


class Engine:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.exchanges: dict[str, Exchange] = {
            e.id: Exchange(e, cfg.live, cfg.orderbook_depth) for e in cfg.exchanges}
        self.risk = RiskManager(cfg.risk)
        self.db = Storage(cfg.db_path)
        self.notify = Notifier(cfg.telegram)
        self.balances: dict[str, dict[str, float]] = {}
        self.balances_ts = 0.0
        self.running = False
        self.loop_count = 0
        self.last_loop_ts = time.time()
        self.last_snapshot = 0.0
        self.last_report_day = ""
        self.last_block_log = 0.0
        self.alert_times: dict[str, float] = {}
        self.tri_cache: dict[str, dict] = {}
        self.connected: set[str] = set()
        self._runner: web.AppRunner | None = None

    # ================= ciclo de vida =================
    async def start(self) -> None:
        await self._connect_missing()
        if len(self.connected) == 0:
            raise RuntimeError("Nenhuma exchange disponível")
        await self.refresh_balances(force=True)
        await self._start_status_server()
        self.running = True
        msg = (f"🤖 ArbBot iniciado em modo {self.cfg.mode.upper()} | exchanges: {', '.join(sorted(self.connected))}"
               f" | cross={'on' if self.cfg.cross.enabled else 'off'} tri={'on' if self.cfg.triangular.enabled else 'off'}")
        self.db.event("INFO", msg)
        await self.notify.send(msg)

    async def stop(self) -> None:
        self.running = False
        for ex in self.exchanges.values():
            await ex.close()
        if self._runner:
            await self._runner.cleanup()
            self._runner = None

    async def _connect_missing(self) -> None:
        pending = [ex for ex in self.exchanges.values() if ex.id not in self.connected]
        if not pending:
            return
        res = await asyncio.gather(*(ex.connect(retries=3) for ex in pending), return_exceptions=True)
        for ex, r in zip(pending, res):
            if isinstance(r, Exception):
                log.error("%s indisponível: %s", ex.id, r)
            else:
                self.connected.add(ex.id)

    def active(self) -> list[Exchange]:
        return [ex for ex in self.exchanges.values() if ex.id in self.connected and ex.available]

    async def run(self) -> None:
        await self.start()
        try:
            while self.running:
                t0 = time.time()
                try:
                    await self.iteration()
                except asyncio.CancelledError:
                    raise
                except Exception as e:  # noqa: BLE001  — o ciclo nunca morre por um erro isolado
                    log.exception("Erro no ciclo: %s", e)
                    self.db.event("ERROR", f"ciclo: {e}")
                self.last_loop_ts = time.time()
                self.loop_count += 1
                await asyncio.sleep(max(0.0, self.cfg.loop_interval_s - (time.time() - t0)))
        finally:
            await self.stop()

    async def iteration(self) -> None:
        await self.periodic()
        ok, why = self.risk.can_trade()
        if not ok:
            if time.time() - self.last_block_log > 60:
                log.warning("Trading bloqueado: %s", why)
                self.last_block_log = time.time()
            return
        await self.refresh_balances()
        if self.cfg.cross.enabled:
            await self.scan_cross()
        tri = self.cfg.triangular
        if tri.enabled and self.loop_count % max(1, tri.every_n_loops) == 0:
            await self.scan_triangular()

    # ================= saldos =================
    async def refresh_balances(self, force: bool = False) -> None:
        if not force and time.time() - self.balances_ts < 30:
            return
        exs = [self.exchanges[i] for i in self.connected]
        res = await asyncio.gather(*(ex.balances() for ex in exs), return_exceptions=True)
        for ex, r in zip(exs, res):
            if isinstance(r, Exception):
                log.warning("%s: erro a ler saldos: %s", ex.id, r)
                ex.mark_error(self.cfg.risk.exchange_error_cooldown_s, r)
            else:
                self.balances[ex.id] = r
        self.balances_ts = time.time()

    def free(self, ex_id: str, cur: str, spendable: bool = True) -> float:
        amt = self.balances.get(ex_id, {}).get(cur, 0.0)
        return amt * (1 - self.cfg.risk.min_quote_reserve_pct / 100) if spendable else amt

    # ================= cross-exchange =================
    async def scan_cross(self) -> None:
        c = self.cfg.cross
        jobs = [(sym, ex) for sym in c.symbols for ex in self.active() if ex.has(sym)]
        if not jobs:
            return
        res = await asyncio.gather(*(ex.order_book(sym) for sym, ex in jobs), return_exceptions=True)
        books: dict[str, dict[str, object]] = {}
        for (sym, ex), r in zip(jobs, res):
            if isinstance(r, Exception):
                log.debug("%s %s: %s", ex.id, sym, r)
                ex.mark_error(self.cfg.risk.exchange_error_cooldown_s, r)
                continue
            ex.mark_ok()
            if self.risk.book_fresh(r.age_ms):
                books.setdefault(sym, {})[ex.id] = r

        candidates: list[CrossOpp] = []
        for sym, by_ex in books.items():
            base, quote = split(sym)
            for a, b in permutations(by_ex, 2):
                ea, eb = self.exchanges[a], self.exchanges[b]
                opp = evaluate_cross(
                    sym, a, b, by_ex[a], by_ex[b], ea.taker_fee(sym), eb.taker_fee(sym),
                    quote_available=self.free(a, quote), base_available=self.free(b, base, spendable=False),
                    max_trade_quote=c.max_trade_quote,
                    min_trade_quote=max(c.min_trade_quote, ea.min_cost(sym), eb.min_cost(sym)))
                if opp and opp.profit_pct >= c.min_profit_pct:
                    candidates.append(opp)
        if not candidates:
            return
        best = max(candidates, key=lambda o: o.profit_quote)
        log.info("Oportunidade CROSS: %s", best.describe())
        self.db.opportunity("cross", best.describe(), best.profit_quote, best.profit_pct, True)
        await self.execute_cross(best)

    async def execute_cross(self, opp: CrossOpp) -> None:
        c = self.cfg.cross
        bx, sx = self.exchanges[opp.buy_ex], self.exchanges[opp.sell_ex]
        amount = min(bx.amount_to_precision(opp.symbol, opp.amount), sx.amount_to_precision(opp.symbol, opp.amount))
        if amount <= 0 or amount < max(bx.min_amount(opp.symbol), sx.min_amount(opp.symbol)):
            log.info("Quantidade abaixo do mínimo da exchange, ignorado")
            return
        buf = c.slippage_buffer_pct / 100
        buy_r, sell_r = await asyncio.gather(
            bx.execute(opp.symbol, "buy", amount, opp.buy_limit * (1 + buf)),
            sx.execute(opp.symbol, "sell", amount, opp.sell_limit * (1 - buf)))

        fixes: list[OrderResult] = []
        diff = buy_r.filled - sell_r.filled
        ref_price = opp.buy_quote / opp.amount
        if c.unwind_on_partial and abs(diff) * ref_price >= 1.0:
            fixes = await self._rebalance_legs(opp.symbol, diff, bx, sx)

        fb, fs = bx.taker_fee(opp.symbol), sx.taker_fee(opp.symbol)
        realized = sell_r.cost * (1 - fs) - buy_r.cost - buy_r.filled * fb * (buy_r.avg_price or ref_price)
        for f in fixes:
            fee = self.exchanges[f.exchange].taker_fee(opp.symbol)
            realized += f.cost * (1 - fee) if f.side == "sell" else -f.cost
        success = buy_r.ok and sell_r.ok and not buy_r.error and not sell_r.error

        details = {"buy": vars_(buy_r), "sell": vars_(sell_r), "fixes": [vars_(f) for f in fixes]}
        self.db.trade("cross", self.cfg.mode, opp.describe(), opp.profit_quote, realized, success, details)
        self.risk.record(realized, success)
        icon = "✅" if success else "⚠️"
        await self.notify.send(f"{icon} CROSS {opp.symbol} {opp.buy_ex}→{opp.sell_ex}\n"
                               f"qtd {amount:.6g} | esperado {opp.profit_quote:+.4f} | real {realized:+.4f}"
                               + (f"\nerros: {buy_r.error} {sell_r.error}".rstrip() if not success else ""))
        await self.refresh_balances(force=True)

    async def _rebalance_legs(self, symbol: str, diff: float, bx: Exchange, sx: Exchange) -> list[OrderResult]:
        """Uma perna executou mais do que a outra: fecha a diferença a mercado para ficar neutro em base."""
        log.warning("Pernas desequilibradas em %s (dif. %.8f) — a corrigir", symbol, diff)
        if diff > 0:   # comprámos mais do que vendemos → vender o excesso
            order = [(sx, "sell"), (bx, "sell")]
        else:          # vendemos mais do que comprámos → recomprar
            order = [(bx, "buy"), (sx, "buy")]
        for ex, side in order:
            r = await ex.execute(symbol, side, abs(diff))
            if r.ok:
                return [r]
            log.error("Correção falhou em %s: %s", ex.id, r.error)
        await self.notify.send(f"🚨 Não foi possível equilibrar {symbol} (dif. {diff:.8f}). Verificar manualmente!")
        return []

    # ================= triangular =================
    async def _tri_setup(self, ex: Exchange, tickers: dict) -> dict:
        t = self.cfg.triangular
        cache = self.tri_cache.get(ex.id)
        if cache and time.time() - cache["built"] < t.rebuild_cycles_minutes * 60:
            return cache
        spot = {s: m for s, m in ex.markets.items()
                if m.get("spot") and m.get("active") is not False and s in tickers}
        vol = {s: usd_volume(s, tickers) for s in spot}
        ranked = sorted(spot, key=lambda s: vol[s], reverse=True)
        keep = {s: spot[s] for s in ranked[: t.max_markets] if vol[s] >= t.min_quote_volume_24h}
        cycles = [cy for sc in t.start_currencies for cy in find_cycles(keep, sc)]
        fees = {s: ex.taker_fee(s) for s in keep}
        cache = {"built": time.time(), "cycles": cycles, "fees": fees}
        self.tri_cache[ex.id] = cache
        log.info("%s: %d ciclos triangulares em %d mercados", ex.id, len(cycles), len(keep))
        return cache

    async def scan_triangular(self) -> None:
        t = self.cfg.triangular
        for ex in self.active():
            if t.exchanges and ex.id not in t.exchanges:
                continue
            try:
                tickers = await ex.tickers()
            except Exception as e:  # noqa: BLE001
                ex.mark_error(self.cfg.risk.exchange_error_cooldown_s, e)
                continue
            if not tickers:
                continue
            cache = await self._tri_setup(ex, tickers)
            scored = [(quick_rate(cy, tickers, cache["fees"]), cy) for cy in cache["cycles"]]
            scored = sorted((s for s in scored if s[0] > 1.0), key=lambda s: s[0], reverse=True)[: t.max_cycles_to_check]
            if not scored:
                continue
            symbols = sorted({leg.symbol for _, cy in scored for leg in cy})
            res = await asyncio.gather(*(ex.order_book(s) for s in symbols), return_exceptions=True)
            books = {s: b for s, b in zip(symbols, res)
                     if not isinstance(b, Exception) and self.risk.book_fresh(b.age_ms)}
            best: TriOpp | None = None
            for _, cy in scored:
                start = cy[0].src
                max_amt = min(self.free(ex.id, start), t.max_trade_quote)
                if max_amt < t.min_trade_quote:
                    continue
                opp = best_size(ex.id, cy, books, cache["fees"], max_amt, t.min_trade_quote)
                if opp and opp.profit_pct >= t.min_profit_pct and (best is None or opp.profit > best.profit):
                    best = opp
            if best:
                log.info("Oportunidade TRIANGULAR: %s", best.describe())
                self.db.opportunity("triangular", best.describe(), best.profit, best.profit_pct, True)
                await self.execute_triangular(ex, best)
                return  # uma execução por ciclo

    async def execute_triangular(self, ex: Exchange, opp: TriOpp) -> None:
        buf = self.cfg.triangular.slippage_buffer_pct / 100
        amount, holding = opp.start_amount, opp.start
        results: list[OrderResult] = []
        success = True
        for i, leg in enumerate(opp.legs):
            fee = ex.taker_fee(leg.symbol)
            if leg.side == "buy":
                limit = opp.limits[i] * (1 + buf)
                r = await ex.execute(leg.symbol, "buy", amount / limit, limit, quote_amount=amount)
                received = r.filled * (1 - fee)
            else:
                limit = opp.limits[i] * (1 - buf)
                r = await ex.execute(leg.symbol, "sell", amount, limit)
                received = r.cost * (1 - fee)
            results.append(r)
            if not r.ok:
                success = False
                log.error("Perna %d (%s) falhou: %s", i + 1, leg.symbol, r.error or "sem preenchimento")
                break
            amount, holding = received, leg.dst

        if holding != opp.start:
            rec = await self._recover(ex, holding, amount, opp.start)
            if rec:
                results.append(rec)
                amount = rec.filled * (1 - ex.taker_fee(rec.symbol)) if rec.side == "buy" \
                    else rec.cost * (1 - ex.taker_fee(rec.symbol))
            else:
                amount = 0.0
                await self.notify.send(f"🚨 [{ex.id}] ficou com {holding} após falha no triangular — verificar!")

        realized = amount - opp.start_amount
        self.db.trade("triangular", self.cfg.mode, opp.describe(), opp.profit, realized, success,
                      {"legs": [vars_(r) for r in results]})
        self.risk.record(realized, success)
        await self.notify.send(f"{'✅' if success else '⚠️'} TRI {opp.path()} [{ex.id}]\n"
                               f"esperado {opp.profit:+.4f} | real {realized:+.4f} {opp.start}")
        await self.refresh_balances(force=True)

    async def _recover(self, ex: Exchange, cur: str, amount: float, start: str) -> OrderResult | None:
        """Converte de volta para a moeda inicial uma posição intermédia deixada por uma perna falhada."""
        leg: Leg | None = _leg(ex.markets, cur, start)
        if not leg or amount <= 0:
            return None
        log.warning("A recuperar %.8f %s → %s via %s", amount, cur, start, leg.symbol)
        if leg.side == "sell":
            r = await ex.execute(leg.symbol, "sell", amount)
        else:
            book = await ex.order_book(leg.symbol)
            base_amt = fill_by_quote(book.asks, amount).base
            r = await ex.execute(leg.symbol, "buy", base_amt, quote_amount=amount)
        return r if r.ok else None

    # ================= tarefas periódicas =================
    async def periodic(self) -> None:
        now = time.time()
        if now - self.last_snapshot >= self.cfg.balance_snapshot_minutes * 60:
            self.last_snapshot = now
            await self.refresh_balances(force=True)
            for ex_id, bal in self.balances.items():
                self.db.balances(ex_id, bal)
            await self.check_inventory()
            if len(self.connected) < len(self.exchanges):
                await self._connect_missing()  # tenta religar exchanges que falharam
        utc = datetime.now(timezone.utc)
        day = utc.strftime("%Y-%m-%d")
        if utc.hour == self.cfg.daily_report_hour_utc and day != self.last_report_day:
            self.last_report_day = day
            await self.daily_report()

    async def check_inventory(self) -> None:
        """Avisa quando o inventário fica todo concentrado numa exchange (precisa de rebalanceamento manual)."""
        if len(self.connected) < 2 or not self.cfg.cross.enabled:
            return
        currencies = {c for s in self.cfg.cross.symbols for c in split(s)}
        for cur in currencies:
            amounts = {ex: self.balances.get(ex, {}).get(cur, 0.0) for ex in self.connected}
            total = sum(amounts.values())
            if total <= 0:
                continue
            for ex, a in amounts.items():
                share = a / total * 100
                key = f"{cur}:{ex}"
                if share >= self.cfg.imbalance_alert_pct and time.time() - self.alert_times.get(key, 0) > 6 * 3600:
                    self.alert_times[key] = time.time()
                    dist = ", ".join(f"{k}={v:.6g}" for k, v in amounts.items())
                    await self.notify.send(f"⚖️ Inventário de {cur} concentrado em {ex} ({share:.0f}%). "
                                           f"Considere transferir para equilibrar. {dist}")

    async def daily_report(self) -> None:
        s = self.db.stats(since=time.time() - 86400)
        lines = [f"📊 Relatório 24h ({self.cfg.mode})",
                 f"trades: {s['trades']} (ok {s['successful']}) | PnL: {s['realized_pnl']:+.4f}",
                 f"oportunidades vistas: {s['opportunities_seen']}"]
        for k, v in s["by_kind"].items():
            lines.append(f"  {k}: {v['trades']} trades, {v['pnl'] or 0:+.4f}")
        await self.notify.send("\n".join(lines))

    # ================= estado HTTP =================
    async def _start_status_server(self) -> None:
        if not self.cfg.status_port:
            return
        app = web.Application()
        app.router.add_get("/health", self._health)
        app.router.add_get("/stats", self._stats)
        self._runner = web.AppRunner(app)
        await self._runner.setup()
        try:
            await web.TCPSite(self._runner, "0.0.0.0", self.cfg.status_port).start()
            log.info("Estado disponível em http://localhost:%d/stats", self.cfg.status_port)
        except OSError as e:
            log.warning("Não foi possível abrir a porta %d: %s", self.cfg.status_port, e)

    async def _health(self, _req: web.Request) -> web.Response:
        age = time.time() - self.last_loop_ts
        healthy = self.running and age < max(60, self.cfg.loop_interval_s * 10)
        return web.json_response({"status": "ok" if healthy else "stale", "last_loop_age_s": round(age, 1)},
                                 status=200 if healthy else 503)

    async def _stats(self, _req: web.Request) -> web.Response:
        return web.json_response({
            "mode": self.cfg.mode, "loops": self.loop_count, "risk": self.risk.snapshot(),
            "exchanges": {i: {"connected": i in self.connected, "available": self.exchanges[i].available}
                          for i in self.exchanges},
            "balances": self.balances, "all_time": self.db.stats(), "last_24h": self.db.stats(time.time() - 86400),
            "recent_trades": self.db.recent_trades(10)})


STABLES = {"USDT", "USDC", "USD", "FDUSD", "DAI", "TUSD", "EUR", "BUSD"}


def usd_volume(symbol: str, tickers: dict) -> float:
    """Volume 24h aproximado em USD (converte a moeda de cotação quando não é stablecoin)."""
    t = tickers.get(symbol) or {}
    qv = float(t.get("quoteVolume") or 0)
    if not qv and t.get("baseVolume") and t.get("last"):
        qv = float(t["baseVolume"]) * float(t["last"])
    quote = split(symbol)[1]
    if quote in STABLES:
        return qv
    for st in ("USDT", "USDC", "USD"):
        px = (tickers.get(f"{quote}/{st}") or {}).get("last")
        if px:
            return qv * float(px)
    return 0.0


def vars_(r: OrderResult) -> dict:
    d = dict(vars(r))
    d.pop("raw", None)
    return d
