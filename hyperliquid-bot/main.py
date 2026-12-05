#!/usr/bin/env python3
"""Copy-index Hyperliquid: segue o consenso dos melhores traders da leaderboard.

  python main.py run       corre o bot (reinicia sozinho se houver erro)
  python main.py leaders   mostra os traders que seriam escolhidos agora
  python main.py index     mostra o índice atual (o que o bot compraria) sem operar
  python main.py report    resumo da base de dados
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import signal
import sys
import time
from logging.handlers import RotatingFileHandler

from hlbot.config import load_config
from hlbot.engine import Engine
from hlbot.storage import Storage


def setup_logging(level: str, path: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-9s %(message)s")
    root = logging.getLogger()
    root.setLevel(level)
    for h in (logging.StreamHandler(sys.stdout), RotatingFileHandler(path, maxBytes=10_000_000, backupCount=5)):
        h.setFormatter(fmt)
        root.addHandler(h)
    logging.getLogger("urllib3").setLevel(logging.WARNING)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", nargs="?", default="run", choices=["run", "leaders", "index", "report"])
    ap.add_argument("-c", "--config", default=os.environ.get("HLBOT_CONFIG", "config.yaml"))
    a = ap.parse_args()
    cfg = load_config(a.config)
    if a.command == "report":
        print(json.dumps(Storage(cfg.db_path).summary(), indent=2))
        return
    setup_logging(cfg.log_level, cfg.log_file)

    if a.command in ("leaders", "index"):
        cfg.mode = "paper"
        eng = Engine(cfg)
        eng.reselect()
        for t in eng.traders:
            print(f"{t.address}  score {t.score:.2f}  peso {t.weight*100:4.1f}%  ROI 30d {t.roi_month*100:+6.1f}%  "
                  f"ROI total {t.roi_all*100:+7.1f}%  capital {t.account_value:,.0f} $")
        if a.command == "index":
            market = eng.info.market()
            from hlbot.index import build_index  # noqa: PLC0415
            target = build_index(eng.trader_states({c: m["mark"] for c, m in market.items()}), cfg.index, set(market))
            print("\nÍndice (alavancagem-alvo por moeda):")
            for c, v in sorted(target.leverage.items(), key=lambda kv: -abs(kv[1])):
                lo, sh = target.agree[c]
                print(f"  {c:8s} {'LONG ' if v > 0 else 'SHORT'} {abs(v):.2f}x   ({lo} long / {sh} short)")
            print(f"Total {target.gross:.2f}x  (escala {target.scale:.2f})")
        return

    log = logging.getLogger("main")
    if cfg.live:
        log.warning("⚠️  MODO LIVE: ordens reais na Hyperliquid.")
    backoff = 10
    while True:  # supervisor: recria o motor se rebentar
        eng = Engine(load_config(a.config))
        signal.signal(signal.SIGTERM, lambda *_: setattr(eng, "running", False))
        try:
            eng.run()
            break
        except KeyboardInterrupt:
            break
        except Exception as e:  # noqa: BLE001
            log.exception("Motor caiu: %s. Reinício em %ss", e, backoff)
            time.sleep(backoff)
            backoff = min(backoff * 2, 600)


if __name__ == "__main__":
    main()
