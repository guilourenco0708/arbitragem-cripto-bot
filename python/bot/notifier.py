"""Alertas por Telegram (opcional). Nunca deixa uma falha de rede parar o bot."""
from __future__ import annotations

import logging

import aiohttp

from .config import TelegramCfg

log = logging.getLogger("notify")


class Notifier:
    def __init__(self, cfg: TelegramCfg):
        self.cfg = cfg
        self.enabled = cfg.enabled and bool(cfg.token and cfg.chat_id)

    async def send(self, text: str) -> None:
        log.info("ALERTA: %s", text.replace("\n", " | "))
        if not self.enabled:
            return
        url = f"https://api.telegram.org/bot{self.cfg.token}/sendMessage"
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10)) as s:
                await s.post(url, json={"chat_id": self.cfg.chat_id, "text": text[:4000]})
        except Exception as e:  # noqa: BLE001
            log.warning("Falha ao enviar Telegram: %s", e)
