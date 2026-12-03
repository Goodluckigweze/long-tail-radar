#!/usr/bin/env python3
"""
Long Tail Radar — a Solana long-tail monitoring agent.

Sweeps Solana DEX pools through the CoinGecko Onchain API, scores each
candidate on liquidity, volume anomaly versus its own history, price
momentum and trading activity, attaches explicit risk flags, cross-checks
one figure against a public Solana RPC read, and publishes a dated,
source-cited brief in a fixed house format. On keyed runs it also reads
holder concentration for the finalists from CoinGecko's top-holders
endpoint (Analyst plan and above) and scores it as a risk penalty.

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
        self.holder_top1: float | None = None
        self.holder_top10: float | None = None
        self.holder_count_read: int = 0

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


def enrich_holders(client: CoinGeckoClient, pool: Pool) -> None:
    """Holder concentration from CoinGecko's top-holders read.

    The endpoint is gated to Analyst plan and above, so keyless runs
    skip it and the brief's data notes say so. Percentages are shares
    of total supply exactly as returned. The largest holder can be the
    pool itself or a program account, so the score treats the read as
    a concentration signal, never as proof of insider control.
    """
    if not client.key or not pool.base_address:
        return
    payload = client.get(
        f"/networks/{NETWORK}/tokens/{pool.base_address}/top_holders",
        {"holders": 10},
    )
    if not payload:
        return
    holders = payload.get("data", {}).get("attributes", {}).get("holders", []) or []
    pcts = [fnum(h.get("percentage")) for h in holders]
    pcts = [p for p in pcts if p is not None]
    if not pcts:
        return
    pool.holder_count_read = len(pcts)
    pool.holder_top1 = pcts[0]
    pool.holder_top10 = sum(pcts[:10])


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
        penalty += 15
    elif liq < 100_000:
        flags.append(f"LOW LIQUIDITY — {fmt_usd(liq)} in the pool")
        penalty += 8

    if age is not None and age < 24:
        flags.append(f"BRAND NEW POOL — created {age:.0f}h ago")
        penalty += 10
    elif age is not None and age < 72:
        flags.append(f"NEW POOL — created {age:.0f}h ago")
        penalty += 5

    share = pool.buy_share
    if share is not None and share >= 0.85:
        flags.append(f"ONE-SIDED FLOW — {share * 100:.0f}% of 24h transactions are buys")
        penalty += 10
    elif share is not None and share <= 0.15:
        flags.append(f"ONE-SIDED FLOW — {share * 100:.0f}% of 24h transactions are sells")
        penalty += 10

    if liq > 0 and (pool.vol_h24 or 0) > 8 * liq:
        flags.append(
            f"VOLUME DWARFS LIQUIDITY — 24h volume is {(pool.vol_h24 or 0) / liq:.0f}x the pool"
        )
        penalty += 8

    if pool.unique_traders < 50:
        flags.append(f"FEW TRADERS — {fmt_int(pool.unique_traders)} unique traders in 24h")
        penalty += 8

    if pool.pc_h24 is not None and pool.pc_h24 <= -50:
        flags.append(f"HARD DROP — price down {abs(pool.pc_h24):.0f}% in 24h")
        penalty += 5

    if pool.holder_top10 is not None:
        if pool.holder_top10 >= 50:
            flags.append(
                f"CONCENTRATED HOLDERS — top 10 wallets hold {pool.holder_top10:.0f}% of supply"
            )
            penalty += 12
        elif pool.holder_top10 >= 35:
            flags.append(
                f"HOLDER CONCENTRATION — top 10 wallets hold {pool.holder_top10:.0f}% of supply"
            )
            penalty += 6

    if pool.holder_top1 is not None and pool.holder_top1 >= 25:
        flags.append(f"WHALE WALLET — one wallet holds {pool.holder_top1:.0f}% of supply")
        penalty += 8

    return flags, penalty


def score_pool(pool: Pool) -> None:
    liq = pool.reserve_usd or 0

    liq_score = 25 * clamp01(math.log10(max(liq, 1) / 1_000) / 3)

    if pool.anomaly is not None:
        anom_score = 30 * clamp01((pool.anomaly - 1) / 4)
    else:
        turnover = (pool.vol_h24 or 0) / liq if liq else 0
        anom_score = 15 * clamp01(turnover / 3)  # proxy, worth at most half

    mom_inputs = [
        (pool.pc_h6 if pool.pc_h6 is not None else pool.ohlcv_mom_6h, 0.5),
        (pool.pc_h24 if pool.pc_h24 is not None else pool.ohlcv_mom_24h, 0.3),
        (pool.pc_h1, 0.2),
    ]
    weighted = sum((v or 0) * w for v, w in mom_inputs)
    mom_score = 25 * clamp01(abs(weighted) / 60)

    act_base = 20 * clamp01(math.log10(max(pool.unique_traders, 1)) / 3)
    share = pool.buy_share
    balance = 1 - abs(share - 0.5) * 2 if share is not None else 0.5
    act_score = act_base * (0.6 + 0.4 * balance)

    pool.parts = {
        "liquidity": liq_score,
        "volume anomaly": anom_score,
        "momentum": mom_score,
        "activity": act_score,
    }
    pool.flags, pool.penalty = risk_flags(pool)
    raw = sum(pool.parts.values())
    pool.score = max(0.0, min(100.0, raw - pool.penalty))

    reasons = []
    if pool.anomaly is not None and pool.anomaly >= 1.8:
        reasons.append(f"Volume running {pool.anomaly:.1f}x its own recent baseline")
    if liq >= 100_000:
        reasons.append(f"Liquidity {fmt_usd(liq)} — deep for the long tail")
    if abs(weighted) >= 15:
        reasons.append(f"Momentum {weighted:+.0f}% weighted across 1h / 6h / 24h")
    if pool.unique_traders >= 500:
        reasons.append(f"{fmt_int(pool.unique_traders)} unique traders in 24h")
    if not reasons:
        reasons.append("Steady activity across all four inputs, no single spike")
    pool.reasons = reasons


# --------------------------------------------------------------------------
# Sweep
# --------------------------------------------------------------------------

def fetch_pool_list(client: CoinGeckoClient, path: str,
                    extra_params: dict | None = None) -> tuple[list[Pool], int]:
    params = {"include": "base_token,quote_token,dex", "page": 1}
    if extra_params:
        params.update(extra_params)
    payload = client.get(path, params)
    if not payload:
        return [], 0
    included = index_included(payload)
    pools = [Pool(raw, included) for raw in payload.get("data", []) or []]
    return pools, len(pools)


def sweep(client: CoinGeckoClient) -> tuple[dict[str, Pool], dict[str, int]]:
    sources = {
        "trending": (f"/networks/{NETWORK}/trending_pools", None),
        "top volume": (f"/networks/{NETWORK}/pools?sort=h24_volume_usd_desc", None),
        "new pools": (f"/networks/{NETWORK}/new_pools", None),
    }
    if client.key:
        # Megafilter is Analyst plan and above. On keyed runs it adds a
        # fourth source: every Solana pool already above the radar's own
        # floors, not just the trending, top and new lists, so active
        # pools those lists miss still get scored. The filters are the
        # radar's floors only; judging quality stays the radar's job.
        sources["megafilter"] = (
            "/pools/megafilter",
            {
                "networks": NETWORK,
                "reserve_in_usd_min": 5_000,
                "h24_volume_usd_min": 1_000,
                "sort": "h24_volume_usd_desc",
            },
        )
    universe: dict[str, Pool] = {}
    counts: dict[str, int] = {}
    for label, (path, extra) in sources.items():
        pools, n = fetch_pool_list(client, path, extra)
        counts[label] = n
        log(f"swept {label}: {n} pools")
        for p in pools:
            if p.address and p.address not in universe:
                universe[p.address] = p
    return universe, counts


# --------------------------------------------------------------------------
# Brief rendering — the user's house format
# --------------------------------------------------------------------------

def section(title: str) -> list[str]:
    return ["", SEP, title, SEP]


def candidate_block(rank: int, p: Pool) -> list[str]:
    lines = [f"{rank}. {p.base_name} / {p.quote_symbol} — {p.dex}"]
    lines.append(f"Score: {p.score:.0f} / 100 (attention score, not a buy signal)")
    lines.append(f"Price: {fmt_usd(p.price_usd)}")
    lines.append(f"Liquidity: {fmt_usd(p.reserve_usd)}")
    lines.append(f"Volume 24h: {fmt_usd(p.vol_h24)}")
    if p.anomaly is not None:
        lines.append(f"Volume anomaly: {p.anomaly:.1f}x its own recent baseline (hourly OHLCV)")
    else:
        lines.append("Volume anomaly: n/a — OHLCV history too short, proxy used in score")
    mom = p.pc_h24 if p.pc_h24 is not None else p.ohlcv_mom_24h
    lines.append(f"Momentum: {fmt_pct(mom)} in 24h, {fmt_pct(p.pc_h1)} in 1h")
    share = p.buy_share
    if share is not None:
        lines.append(
            f"Flow: buys are {share * 100:.0f}% of 24h transactions "
            f"({fmt_int(p.buys)} buys / {fmt_int(p.sells)} sells)"
        )
    lines.append(f"Unique traders 24h: {fmt_int(p.unique_traders)}")
    if p.holder_top10 is not None:
        lines.append(
            f"Holders: top wallet {p.holder_top1:.1f}% of supply, top 10 hold "
            f"{p.holder_top10:.1f}% (CoinGecko top-holders read)"
        )
    age = p.age_hours
    if age is not None:
        lines.append(f"Pool age: {age:.0f} hours")
    lines.append("Why it scored:")
    for r in p.reasons:
        lines.append(f"  - {r}")
    lines.append("Score parts: " + ", ".join(f"{k} {v:.0f}" for k, v in p.parts.items())
               + (f", risk penalty -{p.penalty:.0f}" if p.penalty else ", no risk penalty"))
    if p.flags:
        lines.append("Risk flags:")
        for fl in p.flags:
            lines.append(f"  ! {fl}")
    else:
        lines.append("Risk flags: none")
    lines.append(f"Pool address: {p.address}")
    lines.append(f"Token address: {p.base_address}")
    return lines


def render_brief(scored: list[Pool], counts: dict[str, int], universe_size: int,
                 filtered_out: int, majors_out: int, cross: dict | None,
                 client: CoinGeckoClient, top_n: int) -> str:
    now = datetime.now(timezone.utc)
    out: list[str] = []
    out.append("LONG TAIL RADAR")
    out.append("Solana long-tail pool brief — what is moving, why it scored, what the risk is")
    out.append(f"Date: {now.strftime('%A, %d %B %Y')}")
    out.append(f"Run time: {now.strftime('%H:%M UTC')}")
    out.append(ATTRIBUTION)

    out += section("MARKET PULSE")
    out.append(f"Pools swept: {universe_size} unique Solana pools")
    out.append("  - " + ", ".join(f"{k}: {v}" for k, v in counts.items()))
    out.append(f"Pools scored: {len(scored)}")
    out.append(f"Pools below the floors (liquidity < $5,000 or 24h volume < $1,000): {filtered_out}")
    out.append(f"Majors pools above the floors (SOL / stables / wrapped majors): {majors_out}")
    out.append("  Counted as market context only — the radar ranks the long tail, not majors.")
    if scored:
        total_vol = sum(p.vol_h24 or 0 for p in scored)
        med_liq = statistics.median([p.reserve_usd or 0 for p in scored])
        new_count = sum(1 for p in scored if (p.age_hours or 999) < 24)
        out.append(f"Combined 24h volume across scored pools: {fmt_usd(total_vol)}")
        out.append(f"Median liquidity across scored pools: {fmt_usd(med_liq)}")
        out.append(f"Scored pools created in the last 24h: {new_count}")

    out += section("TOP CANDIDATES")
    if not scored:
        out.append("No pools passed the floors on this run. See DATA NOTES.")
    for i, p in enumerate(scored[:top_n], start=1):
        out += candidate_block(i, p)
        out.append("")

    watch = [p for p in scored[top_n:] if len(p.flags) >= 2][:4]
    out += section("RISK WATCH")
    if watch:
        out.append("Scored pools carrying two or more risk flags — visible, not hidden:")
        out.append("")
        for p in watch:
            out.append(f"{p.base_name} / {p.quote_symbol} — score {p.score:.0f} / 100")
            for fl in p.flags:
                out.append(f"  ! {fl}")
            out.append(f"Pool address: {p.address}")
            out.append("")
    else:
        out.append("No additional multi-flag pools beyond the top list on this run.")

    out += section("CROSS-CHECK — SOLANA RPC VS COINGECKO")
    if cross:
        out.append(f"Token checked: {cross['symbol']} ({cross['mint']})")
        out.append(f"CoinGecko total supply: {cross['cg_supply']}")
        out.append(f"Solana RPC getTokenSupply: {cross['rpc_supply']}")
        out.append(f"RPC endpoint: {cross['rpc']}")
        out.append(f"Verdict: {cross['verdict']}")
    else:
        out.append("Cross-check unavailable on this run — see DATA NOTES.")

    out += section("HOW THE SCORE WORKS")
    out.append("Score is out of 100, from four inputs, minus risk penalties.")
    out.append("Liquidity: up to 25. Depth on a log scale, $1k scores 0, $1m scores 25.")
    out.append("Volume anomaly: up to 30. Last 6 hours of volume vs the pool's own")
    out.append("  recent baseline from hourly OHLCV. 1x scores 0, 5x or more scores 30.")
    out.append("Momentum: up to 25. Weighted 1h / 6h / 24h price change, either direction.")
    out.append("Activity: up to 20. Unique 24h traders on a log scale, adjusted")
    out.append("  down when flow is one-sided.")
    out.append("Risk penalties: thin liquidity, brand-new pool, one-sided flow,")
    out.append("  volume dwarfing liquidity, few traders, hard drops, and holder")
    out.append("  concentration on keyed runs (top-10 wallets' share of supply).")
    out.append("Every candidate prints its inputs and its flags. Nothing is hidden.")

    out += section("DATA NOTES AND LIMITS")
    hosts = ", ".join(sorted(client.served_by)) or "none"
    out.append(f"API hosts that served this run: {hosts}")
    if client.key:
        out.append("Access mode: API key from environment (COINGECKO_API_KEY).")
        out.append("Keyed runs add a fourth sweep source, the megafilter endpoint")
        out.append("  (Analyst plan), filtered only to the radar's own floors:")
        out.append("  Solana pools with at least $5,000 reserve and $1,000 of 24h volume.")
    else:
        out.append("Access mode: keyless. api.coingecko.com requires a key for these")
        out.append("  onchain endpoints, so the same CoinGecko onchain dataset was read")
        out.append("  through CoinGecko's public onchain host (GeckoTerminal).")
        out.append("  Set COINGECKO_API_KEY to run against api.coingecko.com directly.")
    for note in client.notes:
        out.append(f"Note: {note}")
    out.append("Recent-trades flow uses the latest 300 trades per finalist pool.")
    if client.key:
        out.append("Holder concentration: the top 6 finalists were read against")
        out.append("  CoinGecko's top-holders endpoint (Analyst plan, Beta data).")
        out.append("  Percentages are shares of total supply as returned. The largest")
        out.append("  holder can be the pool itself or a program account, so read the")
        out.append("  figures as a concentration signal, not proof of insider control.")
    else:
        out.append("Holder concentration is not scored in keyless mode: the")
        out.append("  top-holders endpoint needs an Analyst-plan API key.")
        out.append("  Set COINGECKO_API_KEY to enable it.")
    out.append("")
    out.append("This brief is market monitoring, not financial advice.")
    out.append("Scores rank attention. They are not buy signals and promise nothing.")
    out.append(ATTRIBUTION)
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="Long Tail Radar — Solana long-tail brief agent")
    ap.add_argument("--top", type=int, default=8, help="candidates in the top list (default 8)")
    ap.add_argument("--enrich", type=int, default=12, help="pools enriched with OHLCV (default 12)")
    ap.add_argument("--out", default="output", help="output directory (default ./output)")
    args = ap.parse_args()

    client = CoinGeckoClient()
    universe, counts = sweep(client)
    log(f"unique pools: {len(universe)}")

    above = [p for p in universe.values()
             if (p.reserve_usd or 0) >= 5_000 and (p.vol_h24 or 0) >= 1_000]
    filtered_out = len(universe) - len(above)
    floors = [p for p in above if p.base_symbol.upper() not in MAJOR_BASE_SYMBOLS]
    majors_out = len(above) - len(floors)
    log(f"above floors: {len(above)} (filtered out {filtered_out}, "
        f"majors set aside {majors_out}, candidates {len(floors)})")

    # Lite pre-rank on pool attributes alone, then enrich the leaders.
    for p in floors:
        score_pool(p)
    floors.sort(key=lambda p: p.score, reverse=True)
    leaders = floors[: args.enrich]
    for p in leaders:
        enrich_ohlcv(client, p)
        log(f"OHLCV enriched: {p.name}")
    for p in leaders:
        score_pool(p)  # re-score with anomaly in hand
    floors.sort(key=lambda p: p.score, reverse=True)

    finalists = floors[:6]
    for p in finalists:
        enrich_trades(client, p)
        enrich_holders(client, p)
        log(f"trades enriched: {p.name}")
    # Holder reads can change a finalist's penalty, so re-score and
    # re-sort before the brief ranks anyone.
    for p in finalists:
        score_pool(p)
    floors.sort(key=lambda p: p.score, reverse=True)

    # Cross-check the top candidate's token supply against Solana RPC.
    cross = None
    for p in finalists:
        if not p.base_address:
            continue
        info = token_info(client, p.base_address)
        if not info:
            continue
        cg_supply = fnum(info.get("normalized_total_supply"))
        if cg_supply is None:
            continue
        rpc = solana_rpc_token_supply(p.base_address)
        if not rpc or rpc["ui_amount"] is None:
            continue  # try the next finalist; note is added only if all fail
        rpc_supply = fnum(rpc["ui_amount"])
        rel = abs(rpc_supply - cg_supply) / cg_supply if cg_supply else 0
        cross = {
            "symbol": p.base_symbol,
            "mint": p.base_address,
            "cg_supply": f"{cg_supply:,.2f}",
            "rpc_supply": f"{rpc_supply:,.2f}",
            "rpc": rpc["rpc"],
            "verdict": (
                f"MATCH — RPC and CoinGecko agree within {rel * 100:.3f}%"
                if rel < 0.005
                else f"MISMATCH — figures differ by {rel * 100:.2f}%"
            ),
        }
        log(f"cross-check done for {p.base_symbol}: {cross['verdict']}")
        break
    if cross is None and finalists:
        client.notes.append(
            "Solana RPC cross-check could not be completed on this run "
            "(public RPC endpoints rate-limited or token supply not published)."
        )

    brief = render_brief(floors, counts, len(universe), filtered_out, majors_out,
                         cross, client, args.top)

    os.makedirs(args.out, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M")
    path = os.path.join(args.out, f"long_tail_radar_brief_{stamp}.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(brief)
    log(f"brief written to {path}")
    print(brief, end="")
    return 0


if __name__ == "__main__":
    sys.exit(main())
