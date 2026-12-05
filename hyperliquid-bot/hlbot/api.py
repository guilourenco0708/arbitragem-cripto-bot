"""Cliente mínimo das APIs públicas da Hyperliquid (leitura)."""
from __future__ import annotations

import time

import requests

LEADERBOARD_URL = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"


class HLInfo:
    def __init__(self, base_url: str = "https://api.hyperliquid.xyz", timeout: float = 15):
        self.url = base_url.rstrip("/") + "/info"
        self.s = requests.Session()
        self.timeout = timeout

    def _post(self, payload: dict, retries: int = 3):
        for i in range(retries):
            try:
                r = self.s.post(self.url, json=payload, timeout=self.timeout)
                if r.status_code == 429:
                    time.sleep(2 ** i)
                    continue
                r.raise_for_status()
                return r.json()
            except requests.RequestException:
                if i == retries - 1:
                    raise
                time.sleep(2 ** i)
        raise RuntimeError("Hyperliquid sem resposta")

    def leaderboard(self) -> list[dict]:
        r = self.s.get(LEADERBOARD_URL, timeout=60)
        r.raise_for_status()
        return r.json().get("leaderboardRows", [])

    def user_state(self, address: str) -> dict:
        return self._post({"type": "clearinghouseState", "user": address})

    def all_mids(self) -> dict[str, float]:
        return {k: float(v) for k, v in self._post({"type": "allMids"}).items()}

    def market(self) -> dict[str, dict]:
        """Devolve {coin: {mark, funding, szDecimals, maxLeverage, volume}} para os perpétuos."""
        meta, ctxs = self._post({"type": "metaAndAssetCtxs"})
        out = {}
        for asset, ctx in zip(meta["universe"], ctxs):
            if asset.get("isDelisted"):
                continue
            out[asset["name"]] = {
                "mark": float(ctx.get("markPx") or 0),
                "funding": float(ctx.get("funding") or 0),
                "szDecimals": int(asset.get("szDecimals", 2)),
                "maxLeverage": int(asset.get("maxLeverage", 3)),
                "volume": float(ctx.get("dayNtlVlm") or 0),
            }
        return out
