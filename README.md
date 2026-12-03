# Long Tail Radar

**An agent that watches Solana's long tail so a trader does not have to.**

Thousands of Solana DEX pools trade around the clock. The handful that
matter today look exactly like the thousands that do not — until you
measure them. Long Tail Radar sweeps Solana pools through the CoinGecko
Onchain API, scores each candidate on liquidity, volume anomaly versus
its own history, price momentum and trader activity, prints explicit
risk flags next to every name, cross-checks one figure against a public
Solana RPC read, and publishes a dated, source-cited brief.

Built for the **Solana Long Tail hackathon (Superteam Earn × CoinGecko)**,
**AI Agents** track. Built from scratch during the hackathon window
(1–15 December 2026).

Data by Coingecko API.

![Live run — brief overview](assets/brief_overview.png)
![Scoring close-up](assets/scoring_closeup.png)

## Run it (a judge can do this end to end)

```bash
git clone <this repo>
cd long-tail-radar
pip install -r requirements.txt
python3 long_tail_radar.py
```

That is the whole setup. No account, no key and no wallet are required:
keyless, the agent reads the same CoinGecko onchain dataset through
CoinGecko's public onchain host (see "How CoinGecko API is used").
A full run takes about a minute (keyless calls are politely spaced).

The brief is printed to stdout and saved to
`output/long_tail_radar_brief_<date>_<time>.md`.

Options:

```bash
python3 long_tail_radar.py --top 10        # more candidates in the top list
python3 long_tail_radar.py --enrich 16     # OHLCV-enrich more pools (slower)
python3 long_tail_radar.py --out briefs    # choose the output directory
```

### With your own CoinGecko API key (optional)

Copy `.env.example` to `.env`, or export in your shell:

```bash
export COINGECKO_API_KEY=<your key>     # demo or paid key
export COINGECKO_API_PLAN=demo          # or "pro"
python3 long_tail_radar.py
```

With a key, every call goes to `api.coingecko.com` directly and runs are
faster. **The key is read from the environment only. It is never written
to disk, printed, or committed** — `.env` is in `.gitignore`, and a
leaked key disqualifies a hackathon entry, so the code has no other way
to hold one.

### Sample output

[`samples/sample_brief.md`](samples/sample_brief.md) is a genuine brief
from a real keyed run on 3 December 2026 — 70 pools swept across four
sources including the megafilter, 31 scored, top candidate Quantum Inu
at 85/100 with its risk flag and its holder read printed (top wallet
3.8% of supply, top 10 at 20.2%), and the Solana RPC cross-check
verdict: MATCH. No figures are fabricated; re-run the agent and you get
today's equivalent.

## How CoinGecko API is used

CoinGecko data is the product's core — there is no other market data
source. The agent uses the **CoinGecko Onchain API**:

| Endpoint | What the agent does with it |
|---|---|
| `GET /onchain/networks/solana/trending_pools` | One leg of the sweep |
| `GET /onchain/networks/solana/pools?sort=h24_volume_usd_desc` | Second leg of the sweep |
| `GET /onchain/networks/solana/new_pools` | Third leg — fresh pools enter the radar the day they appear |
| `GET /onchain/networks/solana/pools/{pool}/ohlcv/hour` | Hourly history per candidate: the volume-anomaly baseline and OHLCV momentum |
| `GET /onchain/networks/solana/pools/{pool}/trades` | Latest 300 trades per finalist: buy/sell flow in USD |
| `GET /onchain/networks/solana/tokens/{token}` | Token data, including total supply for the cross-check |
| `GET /onchain/pools/megafilter` | Keyed runs only (Analyst plan): a fourth sweep leg — every Solana pool above the radar's own floors, so active pools outside the three lists still get scored |
| `GET /onchain/networks/solana/tokens/{token}/top_holders` | Keyed runs only (Analyst plan): holder concentration for the top 6 finalists, scored as a risk penalty |

Access modes, stated plainly: `api.coingecko.com` requires an API key
for these onchain endpoints (a keyless call returns 401). With
`COINGECKO_API_KEY` set, the agent uses `api.coingecko.com` directly.
Keyless, it uses CoinGecko's public onchain host
(`api.geckoterminal.com/api/v2`) — the same CoinGecko onchain dataset,
endpoints and response schema, served without a key at lower rate
limits. Every brief states which host served it, in DATA NOTES.

Every output carries the attribution **"Data by Coingecko API"** —
header and footer of every brief.

## How Solana is used

- The subject is Solana itself: every pool, token and address in the
  brief is a Solana address, across PumpSwap, Raydium, Orca, Meteora
  and every other Solana DEX the API surfaces.
- The agent verifies its own data against the chain: for the top
  candidate it compares CoinGecko's total supply figure with a live
  `getTokenSupply` read from a public Solana RPC endpoint, and prints
  both figures and the verdict in the brief.
- Read-only by design: no wallet, no signing, no transactions. The
  track FAQ welcomes research, monitoring and reporting agents; this
  is one, and it says so.

## Bonus use case — LP fee hunting

The same signal that ranks runners also ranks fee opportunities for
liquidity providers. LP fees are paid out of trading volume, so a pool
with high volume relative to its liquidity is where a provider earns
the most per dollar deposited — exactly what the volume anomaly score
and the VOLUME DWARFS LIQUIDITY line measure.

Used that way, the brief is a shortlist: filter the candidates to one
DEX (Meteora pools appear in the sweep alongside PumpSwap, Raydium
and Orca), prefer high volume with real depth and no risk flags, and
treat flagged pools as poor LP candidates however juicy the fees
look.

The honest caveat, printed here the same way the brief prints flags:
fees are only half the LP equation. Impermanent loss is the other
half — a token that runs or dumps while your liquidity sits in the
pool can cost more than the fees earn. The radar is read-only and
manages no positions; it shortlists, you decide.

## How the score works

The score (0–100) is an **attention score** — it ranks what deserves a
closer look. It is not a buy signal, and the brief says so on every
candidate. Four inputs, minus explicit risk penalties:

- **Liquidity (up to 25)** — pool depth on a log scale: $1k scores 0,
  $1M scores 25.
- **Volume anomaly (up to 30)** — the last 6 hours of volume versus the
  pool's own recent baseline (median hourly volume from 96 hours of
  OHLCV). 1× scores 0; 5× or more scores 30. If a pool's history is too
  short, a turnover proxy is used and capped at half marks, and the
  brief says so.
- **Momentum (up to 25)** — weighted 1h / 6h / 24h price change,
  absolute value: movement in either direction earns attention, and
  the direction is printed.
- **Activity (up to 20)** — unique 24h traders on a log scale,
  adjusted down when flow is one-sided.

Floors and set-asides, applied before scoring and printed in the brief:
pools under $5,000 liquidity or $1,000 of 24h volume are filtered out,
and pools whose base token is a major (SOL, stablecoins, wrapped
BTC/ETH, large LSTs) are counted as market context, never ranked — this
is a long-tail radar.

### Risk flags (printed next to every candidate, never hidden)

- THIN LIQUIDITY (< $25k) or LOW LIQUIDITY (< $100k)
- BRAND NEW POOL (< 24h) or NEW POOL (< 72h)
- ONE-SIDED FLOW (≥ 85% buys or ≥ 85% sells in 24h transactions)
- VOLUME DWARFS LIQUIDITY (24h volume > 8× the pool)
- FEW TRADERS (< 50 unique traders in 24h)
- HARD DROP (price down ≥ 50% in 24h)
- CONCENTRATED HOLDERS (top 10 wallets ≥ 50% of supply, keyed runs)
- HOLDER CONCENTRATION (top 10 wallets 35–50% of supply, keyed runs)
- WHALE WALLET (one wallet ≥ 25% of supply, keyed runs)

Each flag also subtracts penalty points, so a pool cannot top the list
on a spike alone. Pools outside the top list carrying two or more flags
are named in the brief's RISK WATCH section.

### Known limits, stated honestly

- Holder concentration is scored on keyed runs only, for the top 6
  finalists: CoinGecko's top-holders endpoint needs an Analyst-plan
  key, so keyless runs skip it and the brief's data notes say so. The
  data is Beta, and the largest holder can be the pool itself or a
  program account, so the brief prints the figures as a concentration
  signal, not as proof of insider control.
- The anomaly baseline is a median of hourly volumes; a pool that was
  dormant and then launches can show a very large multiple. That is
  the arithmetic working as documented, and the flags still apply.
- Public RPC endpoints rate-limit in bursts; the cross-check retries
  and, if it still cannot complete, the brief says so instead of
  inventing a verdict.

## Files

- `long_tail_radar.py` — the agent (single file, Python 3.10+, `requests` only)
- `samples/sample_brief.md` — a real brief from a live run
- `assets/` — screenshots rendered from that real brief
- `DEMO.md` — the demo video production script (narration + shot list)
- `.env.example` — key configuration template (no real keys, ever)

## License

MIT — see `LICENSE`.

*Long Tail Radar is market monitoring, not financial advice. Scores
rank attention; they promise nothing.*
