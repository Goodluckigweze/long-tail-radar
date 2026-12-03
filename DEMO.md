# DEMO VIDEO — PRODUCTION SCRIPT

**Format:** produced programmatically (rendered visuals + generated voice
narration, assembled with ffmpeg). Nobody records anything.
**Target runtime:** ≈ 2 min 45 s. Hard limit: 3 min 00 s.
**Narration:** 273 words ≈ 1 min 50 s at a normal 150 wpm pace; the
balance is pauses, title and end cards.
**Visuals source — real output only:** every frame is rendered from
`samples/sample_brief.md` (the genuine live run of 3 Dec 2026, 11:33 UTC)
or from a terminal capture of the committed agent producing it. If the
agent is re-run for fresher visuals, the narration numbers below must be
re-checked against the new brief before production — they describe the
3 Dec run exactly.

---

## NARRATION — WORD FOR WORD

**Block 1** (over Shot 1)
> Solana's long tail never sleeps. Thousands of pools trade while you
> don't, and the few that matter today look exactly like the thousands
> that don't. Long Tail Radar is an agent that watches them for you.

**Block 2** (over Shot 2)
> Every run, it sweeps sixty Solana pools through the CoinGecko API:
> trending pools, top-volume pools, and brand-new pools. It drops the
> dead pools and sets the majors aside, then scores what is left on
> four inputs: liquidity, volume anomaly against the pool's own
> history, momentum, and trader activity.

**Block 3** (over Shot 3)
> This is a real run, from the third of December. Quantum Inu tops the
> list at eighty-four. Its hourly volume is running at more than seven
> hundred times its own recent baseline, with nearly six thousand
> unique traders in twenty-four hours. But look at the red line. Its
> daily volume is nineteen times the money actually in the pool. The
> radar prints that risk next to every score. Nothing is shown without
> its flags.

**Block 4** (over Shot 4)
> Pools carrying two or more flags drop into the Risk Watch: brand-new
> pools, thin liquidity, hard drops — all named, none hidden.

**Block 5** (over Shot 5)
> And because an agent's numbers must be grounded, the radar checks
> itself. It takes the top token's total supply from CoinGecko, then
> reads the same figure directly from the Solana chain through a
> public RPC call. On this run, they match.

**Block 6** (over Shot 6)
> The score is an attention score. It ranks what deserves your next
> ten minutes. It is not a buy signal, and it promises nothing. Long
> Tail Radar runs on a schedule, keyless or with your own CoinGecko
> key, and publishes the same dated, source-cited brief every time.
> The long tail, watched properly.

---

## SHOT LIST

**SHOT 1 — 0:00–0:18 — Title + terminal**
On screen: dark terminal window. The brief's own header types in
("LONG TAIL RADAR / Solana long-tail pool brief"), then the command
`python3 long_tail_radar.py`.
Narration: Block 1.
On-screen text: "Data by Coingecko API" lower-third, from this shot on.

**SHOT 2 — 0:18–0:45 — The sweep**
On screen: the run's progress lines appearing one by one ("swept
trending: 20 pools … above floors: 25 … candidates 22"), cutting to the
MARKET PULSE section of the real brief (top of
`assets/brief_overview.png`).
Narration: Block 2.

**SHOT 3 — 0:45–1:30 — Scoring close-up**
On screen: `assets/scoring_closeup.png` — candidate #1's full block.
Slow push-in across the score lines. On the words "look at the red
line", the flag line "VOLUME DWARFS LIQUIDITY — 24h volume is 19x the
pool" gets a red outline box.
Narration: Block 3.

**SHOT 4 — 1:30–1:48 — Risk Watch**
On screen: the RISK WATCH section of `samples/sample_brief.md`,
full frame — Jellykit's four flags visible.
Narration: Block 4.

**SHOT 5 — 1:48–2:18 — The cross-check**
On screen: the CROSS-CHECK section of the sample brief. The CoinGecko
supply figure highlights first, then the Solana RPC figure, then the
"Verdict: MATCH" line.
Narration: Block 5.

**SHOT 6 — 2:18–2:45 — Method + end card**
On screen: HOW THE SCORE WORKS section, dissolving to the end card:
"LONG TAIL RADAR — Solana Long Tail Hackathon · AI Agents track" and
"github.com/goodluckigweze (repo link added once pushed)".
Narration: Block 6.
On-screen text: "Data by Coingecko API" centred on the end card.

---

## ON-SCREEN TEXT AND ATTRIBUTION RULES

- "Data by Coingecko API" appears on **every** shot that shows data
  (Shots 2–5, lower-third strip), on the title shot, and on the end
  card. No exceptions — it is a hackathon rule, not a style choice.
- No other logos, tickers or watermarks.
- Burn in subtitles of the narration text (same words as the script).
- Figures on screen are never retyped or rounded for the video; frames
  are renders of the real brief file.

## PRODUCTION NOTES

- Render stills from the brief text at 1920×1080 (the repo's PIL
  renderer pattern, dark background, monospace font).
- Narration: generated voice, ≈150 wpm, one take per block so blocks
  can be re-timed against shots.
- Assemble with ffmpeg: `zoompan` slow push-ins on Shots 2–3, hard
  cuts elsewhere, `xfade` only into the end card. H.264 MP4, 30 fps.
- Final check before export: runtime ≤ 3:00, attribution visible in
  every data shot, every number on screen matches
  `samples/sample_brief.md` character for character.
