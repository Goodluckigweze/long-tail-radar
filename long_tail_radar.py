#!/usr/bin/env python3
"""
Long Tail Radar — a Solana long-tail monitoring agent.

Sweeps Solana DEX pools through the CoinGecko Onchain API, scores each
candidate on liquidity, volume anomaly versus its own history, price
momentum and trading activity, attaches explicit risk flags, cross-checks
one figure against a public Solana RPC read, and publishes a dated,
source-cited brief in a fixed house format.

Read-only. No wallet, no transactions, no trading, no profit promises.
The score is an attention score: it ranks what deserves a closer look,
with the risk printed next to every name. It is not a buy signal.

Data by Coingecko API.

API access
----------
With a key (demo or paid), set COINGECKO_API_KEY in the environment and
everything runs against https://api.coingecko.com/api/v3/onchain.
Without a key, the agent uses CoinGecko's public onchain API host
(GeckoTerminal, https://api.geckoterminal.com/api/v2) — the same CoinGecko
onchain dataset, endpoints and response schema, served keyless — and says
so in the brief's data notes. The key is read from the environment only.
It is never written to disk, printed, or committed.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone

import requests

ATTRIBUTION = "Data by Coingecko API"
NETWORK = "solana"

CG_BASE = "https://api.coingecko.com/api/v3/onchain"
GT_BASE = "https://api.geckoterminal.com/api/v2"
SOLANA_RPCS = [
    "https://api.mainnet-beta.solana.com",
    "https://solana-rpc.publicnode.com",
]

SEP = "─" * 64

# Pools whose base token is a major (wrapped SOL, stablecoins, wrapped
# BTC/ETH, big liquid-staking tokens) are market context, not long-tail
# candidates. They are counted in the sweep and the pulse, never ranked.
MAJOR_BASE_SYMBOLS = {
    "SOL", "WSOL", "USDC", "USDT", "USDH", "PYUSD", "USDS",
    "CBBTC", "WBTC", "WETH", "ETH", "STSOL", "MSOL", "JITOSOL",
}


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def log(msg: str) -> None:
    """Progress goes to stderr so stdout stays a clean brief."""
    print(f"» {msg}", file=sys.stderr, flush=True)


def fnum(value, default=None):
    """Parse API numeric strings/floats safely."""
    try:
        if value is None:
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def fmt_usd(v) -> str:
    if v is None:
        return "n/a"
    if v >= 1000:
        return f"${v:,.0f}"
    if v >= 1:
        return f"${v:,.2f}"
    if v >= 0.01:
        return f"${v:.4f}"
    if v >= 0.0001:
        return f"${v:.6f}"
    return f"${v:.3e}"


def fmt_pct(v) -> str:
    if v is None:
        return "n/a"
    return f"{v:+.1f}%"


def fmt_int(v) -> str:
    if v is None:
        return "n/a"
    return f"{int(round(v)):,}"


def parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


# --------------------------------------------------------------------------
# CoinGecko Onchain API client
# --------------------------------------------------------------------------

class CoinGeckoClient:
    """Thin client over the CoinGecko Onchain API.

    With an API key: api.coingecko.com, key sent as a header.
    Keyless: CoinGecko's public onchain host (GeckoTerminal) first — the
    same dataset and schema — with api.coingecko.com keyless as a second
    try. Every call records which host served it, for the brief's notes.
    """

    def __init__(self):
        self.key = os.environ.get("COINGECKO_API_KEY", "").strip()
        plan = os.environ.get("COINGECKO_API_PLAN", "demo").strip().lower()
        self.served_by: set[str] = set()
        self.notes: list[str] = []
        self._last_call = 0.0
        if self.key:
            header = "x-cg-pro-api-key" if plan == "pro" else "x-cg-demo-api-key"
            self.bases = [(CG_BASE, {header: self.key})]
            self.delay = 0.7
            log("CoinGecko API key found in environment — using api.coingecko.com")
        else:
            self.bases = [(GT_BASE, {}), (CG_BASE, {})]
            self.delay = 2.1
            log("No COINGECKO_API_KEY set — keyless mode (public CoinGecko onchain host)")

    def _throttle(self):
        wait = self.delay - (time.time() - self._last_call)
        if wait > 0:
            time.sleep(wait)

    def get(self, path: str, params: dict | None = None) -> dict | None:
        params = params or {}
        last_error = None
        for base, extra_headers in self.bases:
            headers = {"accept": "application/json", **extra_headers}
            for attempt in range(3):
                self._throttle()
                try:
                    resp = requests.get(
                        base + path, headers=headers, params=params, timeout=30
                    )
                    self._last_call = time.time()
                except requests.RequestException as exc:
                    last_error = str(exc)
                    time.sleep(2 * (attempt + 1))
                    continue
                if resp.status_code == 200:
                    self.served_by.add(base)
                    return resp.json()
                last_error = f"HTTP {resp.status_code} from {base}"
                if resp.status_code == 429:
                    time.sleep(10 * (attempt + 1))
                    continue
                break  # 401/403/404: fall through to the next base
        self.notes.append(f"call failed ({path}): {last_error}")
        return None


# --------------------------------------------------------------------------
# Pool model
# --------------------------------------------------------------------------

class Pool:
    def __init__(self, raw: dict, included: dict):
        a = raw.get("attributes", {})
        rel = raw.get("relationships", {})

        def inc(kind: str) -> dict:
            ref = rel.get(kind, {}).get("data") or {}
            return included.get((ref.get("type"), ref.get("id")), {})

        base = inc("base_token")
        quote = inc("quote_token")
        dex = inc("dex")

        self.address = a.get("address", "")
        self.name = a.get("name", "?")
        self.dex = dex.get("name", "unknown DEX")
        self.base_symbol = base.get("symbol", "?")
        self.base_name = base.get("name", self.base_symbol)
        self.base_address = base.get("address", "")
        self.quote_symbol = quote.get("symbol", "")
        self.price_usd = fnum(a.get("base_token_price_usd"))
        self.reserve_usd = fnum(a.get("reserve_in_usd"))
        self.fdv_usd = fnum(a.get("fdv_usd"))
        self.created_at = parse_ts(a.get("pool_created_at"))

        vol = a.get("volume_usd", {}) or {}
        self.vol_h1 = fnum(vol.get("h1"))
        self.vol_h6 = fnum(vol.get("h6"))
        self.vol_h24 = fnum(vol.get("h24"))

        pc = a.get("price_change_percentage", {}) or {}
        self.pc_h1 = fnum(pc.get("h1"))
        self.pc_h6 = fnum(pc.get("h6"))
        self.pc_h24 = fnum(pc.get("h24"))

        tx = (a.get("transactions", {}) or {}).get("h24", {}) or {}
        self.buys = fnum(tx.get("buys"), 0) or 0
        self.sells = fnum(tx.get("sells"), 0) or 0
        self.unique_traders = fnum(tx.get("unique_traders"), 0) or 0

        # Enrichment (filled later)
        self.anomaly: float | None = None
        self.ohlcv_mom_6h: float | None = None
        self.ohlcv_mom_24h: float | None = None
        self.recent_buy_share: float | None = None
        self.recent_trades: int = 0

        # Scoring output
        self.score: float = 0.0
        self.parts: dict[str, float] = {}
        self.penalty: float = 0.0
        self.flags: list[str] = []
        self.reasons: list[str] = []

    @property
    def age_hours(self) -> float | None:
        if self.created_at is None:
            return None
        return (datetime.now(timezone.utc) - self.created_at).total_seconds() / 3600

    @property
    def buy_share(self) -> float | None:
        total = self.buys + self.sells
        if total <= 0:
            return None
        return self.buys / total


def index_included(payload: dict | None) -> dict:
    out = {}
    if not payload:
        return out
    for item in payload.get("included", []) or []:
        out[(item.get("type"), item.get("id"))] = item.get("attributes", {})
    return out


# --------------------------------------------------------------------------
# Enrichment: OHLCV history, recent trades, token info, Solana RPC check
# --------------------------------------------------------------------------

def enrich_ohlcv(client: CoinGeckoClient, pool: Pool) -> None:
    """Volume anomaly vs the pool's own history + OHLCV momentum."""
    payload = client.get(
        f"/networks/{NETWORK}/pools/{pool.address}/ohlcv/hour",
        {"aggregate": 1, "limit": 96, "currency": "usd"},
    )
    if not payload:
        return
    rows = payload.get("data", {}).get("attributes", {}).get("ohlcv_list", [])
    rows = sorted(rows, key=lambda r: r[0])
    if len(rows) < 12:
        return
    closes = [float(r[4]) for r in rows]
    volumes = [float(r[5]) for r in rows]
    baseline_pool = volumes[:-6] if len(volumes) > 12 else volumes[: len(volumes) // 2]
    baseline = statistics.median(baseline_pool) if baseline_pool else 0.0
    recent = statistics.mean(volumes[-6:])
    if baseline > 0:
        pool.anomaly = recent / baseline
    if len(closes) >= 7 and closes[-7] > 0:
        pool.ohlcv_mom_6h = (closes[-1] / closes[-7] - 1) * 100
    if len(closes) >= 25 and closes[-25] > 0:
        pool.ohlcv_mom_24h = (closes[-1] / closes[-25] - 1) * 100


def enrich_trades(client: CoinGeckoClient, pool: Pool) -> None:
    """Buy/sell split of the most recent trades (up to 300)."""
    payload = client.get(f"/networks/{NETWORK}/pools/{pool.address}/trades")
    if not payload:
        return
    trades = payload.get("data", []) or []
    buy_usd = sell_usd = 0.0
    for t in trades:
        attrs = t.get("attributes", {})
        vol = fnum(attrs.get("volume_in_usd"), 0) or 0
        if attrs.get("kind") == "buy":
            buy_usd += vol
        elif attrs.get("kind") == "sell":
            sell_usd += vol
    pool.recent_trades = len(trades)
    if buy_usd + sell_usd > 0:
        pool.recent_buy_share = buy_usd / (buy_usd + sell_usd)


def token_info(client: CoinGeckoClient, token_address: str) -> dict | None:
    payload = client.get(f"/networks/{NETWORK}/tokens/{token_address}")
    if not payload:
        return None
    return payload.get("data", {}).get("attributes", {})


def solana_rpc_token_supply(mint: str) -> dict | None:
    """getTokenSupply against public Solana RPC endpoints (read-only).

    Public endpoints rate-limit in bursts, so each gets retries with
    backoff before the next endpoint is tried.
    """
    body = {"jsonrpc": "2.0", "id": 1, "method": "getTokenSupply", "params": [mint]}
    for url in SOLANA_RPCS:
        for attempt in range(3):
            try:
                resp = requests.post(url, json=body, timeout=20)
                resp.raise_for_status()
                value = resp.json().get("result", {}).get("value")
                if value and value.get("uiAmountString") is not None:
                    return {"ui_amount": value.get("uiAmountString"), "rpc": url}
                break  # answered but no value (e.g. error body): next endpoint
            except (requests.RequestException, ValueError):
                time.sleep(2 * (attempt + 1))
    return None


# --------------------------------------------------------------------------
# Scoring — transparent, every input printed in the brief
# --------------------------------------------------------------------------

def risk_flags(pool: Pool) -> tuple[list[str], float]:
    flags: list[str] = []
    penalty = 0.0
    liq = pool.reserve_usd or 0
    age = pool.age_hours

    if liq < 25_000:
        flags.append(f"THIN LIQUIDITY — only {fmt_usd(liq)} in the pool")
