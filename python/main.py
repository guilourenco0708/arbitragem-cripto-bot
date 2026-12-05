#!/usr/bin/env python3
"""ArbBot — bot de arbitragem de criptomoedas (entre exchanges + triangular).

Uso:
  python main.py run     [-c config.yaml]   # corre o bot (supervisionado, reinicia sozinho)
  python main.py scan    [-c config.yaml]   # só procura oportunidades uma vez, sem executar
  python main.py report  [-c config.yaml]   # mostra estatísticas da base de dados
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import sys
from logging.handlers import RotatingFileHandler

from bot.config import load_config
from bot.engine import Engine
from bot.storage import Storage


def setup_logging(level: str, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-8s %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    for h in (logging.StreamHandler(sys.stdout), RotatingFileHandler(path, maxBytes=10_000_000, backupCount=5)):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("ccxt").setLevel(logging.WARNING)


async def supervise(cfg_path: str) -> None:
    """Corre o motor e reinicia-o com backoff exponencial se rebentar."""
    log = logging.getLogger("main")
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows
            pass

    backoff = 5
    while not stop.is_set():
        cfg = load_config(cfg_path)  # relê a config a cada reinício
        engine = Engine(cfg)
        task = asyncio.create_task(engine.run())
        waiter = asyncio.create_task(stop.wait())
        done, _ = await asyncio.wait({task, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if waiter in done:
            log.info("Sinal de paragem recebido, a terminar…")
            engine.running = False
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            await engine.stop()
            break
        waiter.cancel()
        err = task.exception()
        log.error("Motor parou (%s). Reinício em %ss", err, backoff)
        try:
            await engine.notify.send(f"♻️ Motor reiniciado após erro: {err}")
        except Exception:  # noqa: BLE001
            pass
        await engine.stop()
        try:
            await asyncio.wait_for(stop.wait(), timeout=backoff)
        except asyncio.TimeoutError:
            pass
        backoff = min(backoff * 2, 300)


async def scan_once(cfg_path: str) -> None:
    cfg = load_config(cfg_path)
    cfg.status_port = 0
    engine = Engine(cfg)
    found: list[str] = []

    async def capture_cross(opp):
        found.append("CROSS " + opp.describe())

    async def capture_tri(_ex, opp):
        found.append("TRI   " + opp.describe())

    engine.execute_cross = capture_cross          # type: ignore[assignment]
    engine.execute_triangular = capture_tri       # type: ignore[assignment]
    # no scan, mostrar também oportunidades abaixo do limiar
    cfg.cross.min_profit_pct = -1.0
    cfg.triangular.min_profit_pct = -1.0
    try:
        await engine._connect_missing()
        await engine.refresh_balances(force=True)
        await engine.scan_cross()
        if cfg.triangular.enabled:
            await engine.scan_triangular()
    finally:
        await engine.stop()
    print("\n".join(found) if found else "Nenhuma oportunidade (nem negativa) encontrada com os saldos atuais.")


def report(cfg_path: str) -> None:
    cfg = load_config(cfg_path)
    db = Storage(cfg.db_path)
    print(json.dumps({"all_time": db.stats(), "recent": db.recent_trades(15)}, indent=2, default=str))


def main() -> None:
    ap = argparse.ArgumentParser(description="ArbBot")
    ap.add_argument("command", nargs="?", default="run", choices=["run", "scan", "report"])
    ap.add_argument("-c", "--config", default=os.environ.get("ARBBOT_CONFIG", "config.yaml"))
    args = ap.parse_args()
    if args.command == "report":
        report(args.config)
        return
    cfg = load_config(args.config)
    setup_logging(cfg.log_level, cfg.log_file)
    if cfg.live:
        logging.getLogger("main").warning("⚠️  MODO LIVE: serão enviadas ordens reais com dinheiro real.")
    asyncio.run(supervise(args.config) if args.command == "run" else scan_once(args.config))


if __name__ == "__main__":
    main()
