# Solana Pool Radar

A rug-risk radar for brand-new Solana pools, built on the CoinGecko API (GeckoTerminal on-chain endpoints).

It watches pools the moment they show up, gives each one a transparent 0-100 risk score, and then looks at the same pool again about 1 hour and 24 hours later. That second look is the point: of the pools we actually saw, how many were rugged, and did the first-sighting score line up with what happened?

Built during the CoinGecko API x Superteam "Long Tail" hackathon (Analytics, Data & Media track), December 2026, by [@xCryptoAlucard](https://x.com/xCryptoAlucard).

Flags and scores are heuristics computed from public market data. They are not a security audit and **not financial advice**. The app does not recommend buying or selling anything, and it never builds, signs or sends a transaction.

![Rug rate by risk bucket, old score vs fixed score](docs/rug_rate_chart.png)

## Finding: my first risk score ran backwards

The first rubric treated thin pools as risky: low liquidity, few traders, a low GT score, few holders. When the 24h checks came in, that was upside down. Thin pools on Solana are mostly launchpad bonding curves (Pump.fun and similar), and those rarely lose their liquidity within 24 hours. The pools that got drained were freshly opened AMM pools and graduated launchpad pools, which looked healthy on those checks and landed in the "lower" bucket.

The current score is based on pool type instead (see "What the score is" below). Same pools, share rugged within 24h:

| Bucket | Old rubric (recomputed) | Current score |
| --- | ---: | ---: |
| lower | 709 / 1,423 = 49.8% | 328 / 4,968 = 6.6% |
| elevated | 872 / 6,390 = 13.6% | 339 / 1,727 = 19.6% |
| high | 0 / 18 = 0.0% | 914 / 1,136 = 80.5% |

How to read this honestly:

- **n = 7,831** new pools from the new-pools feed with a finalized score and a 24h check taken within 10 minutes of the mark.
- **Window:** pools first seen 8 Dec 2026 15:16 UTC to 10 Dec 2026 15:08 UTC. Collection started 8 Dec 11:21 UTC. It was not continuous: the collector had 36 logged gaps (stopped process or paused machine), the longest about 13 hours on 10-11 Dec. They are stored in `collector_gaps`.
- **Rugged** means liquidity at or below 10% of the first sighting, or price down 90% or more at the checkpoint.
- **The old score is recomputed.** When the rubric changed on 10 Dec, stored scores were overwritten. The old score here is the sum of the stored points of the old checks, which are still kept on every pool as context. On 10 Dec, before the rewrite, the stored old scores gave 56.0% / 13.3% / 0.0% on 7,716 pools; the recomputed figure is close but not identical, and only 18 pools fall in the old "high" bucket.
- This is a description of one three-day sample of a noisy market, not a prediction. The score is a filter, not a token pick.

Reproduce it from your own database (read-only):

```bash
python scripts/rug_rate_report.py data/radar.db --first-seen-before 2026-12-10T15:09:00Z
```

## Dashboard

![Solana Pool Radar dashboard](docs/dashboard.png)

## Run it

Python 3.11 or newer.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m radar
```

Open http://127.0.0.1:8741

That one command starts the collector and the dashboard. The collector polls GeckoTerminal, writes SQLite at `data/radar.db`, and the page refreshes itself. On the keyless API the first scores usually show up within a minute, because token info is paced under the public rate limit.

Other entry points:

```bash
python -m radar collect --once   # one pass, prints a table, then exits
python -m radar serve            # dashboard only, reading the database that already exists
python -m radar collect          # collector loop without the dashboard
```

Copy `.env.example` to `.env` if you have a key. Leave the key empty to stay on the public GeckoTerminal API. The key is read from the environment only. `.env` is gitignored, and request logs record the host and the HTTP status, not the header value.

```
COINGECKO_API_KEY=
# COINGECKO_DEMO_API_KEY=
```

Never paste a key into an issue, a screenshot or a commit.

`COINGECKO_API_KEY` switches every on-chain call to `https://pro-api.coingecko.com/api/v3/onchain` with the `x-cg-pro-api-key` header, and turns on the Pro-only calls below. `COINGECKO_DEMO_API_KEY` is used only when the Pro key is empty; it calls `https://api.coingecko.com/api/v3/onchain` with `x-cg-demo-api-key`. Demo does not enable megafilter, top holders, or the holders chart.

Optional: `SOLANA_RPC_URL` (default is the public mainnet endpoint; set it to `off` to skip mint reads), `RADAR_PORT` (default `8741`) and `RADAR_HOST` (default `127.0.0.1`, so the dashboard is reachable only from this machine; set `0.0.0.0` only if you intentionally want to expose it).

To keep the collector running unattended, start it through the supervisor. It restarts the radar if it exits, and kills and restarts it if the collector heartbeat (`data/heartbeat`) is more than `RADAR_STALE_SECONDS` (default 240) old:

```bash
setsid nohup scripts/supervise_radar.sh >/dev/null 2>&1 &
```

Delete `data/radar.db` to start the survival clock over.

Tests (46 pass; no network or API key needed, HTTP is mocked):

```bash
pytest
```

## What the score is

Higher is riskier. Since 10 Dec 2026 the score comes from two checks, pool type and thin curve reserve, and is capped at 100. It is fixed the first time token info comes back for that pool, so a later holder update does not rewrite the number that gets compared with survival.

Why it changed: the first rubric treated low liquidity, few traders, a low GT score and few holders as risk. On the finalized 24h checks collected from 8 Dec 2026 (within 10 minutes of the checkpoint) that score ran backwards: the lower band was rugged 876/1,565 (56.0%), elevated 817/6,134 (13.3%), high 0/17 (0%). Those "thin" signals mostly describe launchpad bonding curves, which rarely lose their liquidity (about 10% rugged). The pools that were drained were newly created open AMM pools and graduated launchpad pools (about 80% rugged), and they looked healthy on the old checks, so they landed in the lower band. The new score uses that split directly. The old checks are still listed on each pool, with their flags, as context only.

| Component | Points | Rule |
| --- | ---: | --- |
| Pool type | 0 or 70 | 0 when the pool is still on a launchpad bonding curve. 70 (high band) for an open AMM pool, or a launchpad pool whose curve is completed (graduated). GeckoTerminal launchpad details decide first (`completed: false` means still on the curve). When they are missing, the DEX name is the fallback: Pump.fun, Meteora DBC, Raydium Launchlab, StonkFun, letsbonk.fun, Moonshot, Moonit and Bags.fm count as bonding curves, every other DEX as an open AMM. **OPEN-AMM** marks the 70-point case. |
| Thin curve reserve | 0 or 40 | 40 (elevated band) when a bonding-curve pool has a reserve under $1,000 or a missing reserve (**THIN-CURVE**). 0 otherwise. It does not apply to open AMM or graduated pools. |

Scores are therefore 0 (lower), 40 (elevated) or 70 (high).

Context only, not added to the score:

| Old check | Old max | Old rule |
| --- | ---: | --- |
| Component | Max | What adds points |
| --- | ---: | --- |
| Liquidity | 18 | 18 under $1k, 15 from $1k up to $5k, 8 from $5k up to $15k, 3 from $15k up to $50k, 0 at $50k or more. **LOW-LIQ** is under $5k. Missing reserve adds 9. |
| Traders | 14 | Unique traders in the h1 window, else buyers+sellers, else buys+sells. 14 under 5, 11 from 5 up to 10, 6 from 10 up to 25, 2 from 25 up to 80, 0 at 80 or more. **FEW-TRADERS** is under 10. Missing counts add 6. |
| GT score | 14 | 14 under 20, 11 from 20 up to 40, 5 from 40 up to 60, 2 from 60 up to 75, 0 at 75 or more. **GT&lt;40** is under 40. Missing score adds 6. |
| Mint authority | 14 | 14 if it is still enabled (**MINT-AUTH**), 0 if not. Unknown adds 6. |
| Freeze authority | 10 | 10 if it is still enabled (**FREEZE-AUTH**), 0 if not. Unknown adds 4. |
| Honeypot | 16 | 16 if `is_honeypot` is true (**HONEYPOT**). False adds 0. Unknown adds 0. Unknown is common on Solana, and megafilter's `no_honeypot` check does not support Solana, so a missing flag is not treated as a honeypot. |
| Holders | 6 | 6 under 20 (**FEW-HOLDERS**), 4 from 20 up to 50, 2 from 50 up to 150, 0 at 150 or more. Missing count adds 2. |
| Concentration | 8 | Developer holding and the higher of the top-10 share and the largest holder. Developer: 8 at 20% or more (**DEV&gt;=20%**), 4 from 10% up to 20%. Top holder or top 10: 8 at 70% or more, 5 from 50% up to 70% (**TOP10** at 50% or more), 2 from 35% up to 50%. When both sides exist, the higher point value is kept and every flag that fired is still shown. Both missing adds 3. |

Bands: 0–39 lower, 40–69 elevated, 70–100 high. The same text is in the dashboard under "How the score and the survival classes are calculated."

The pool's own reported h1 price change is shown on the row and is not part of the score. Price is judged at the checkpoint.

If GeckoTerminal and the Solana mint account disagree about mint or freeze authority, the score treats the authority as enabled and the detail line says they disagreed.

### Worked example from a real keyless response

Captured 7 Dec 2026 from `GET /networks/solana/new_pools` and `GET /networks/solana/tokens/{address}/info`. Pool `att / SOL` on pump-fun, created `2026-12-07T13:40:53Z`, pool `CszJua93mMBFbWL4pzS1Ro2qEA2tcAgQiiaFi4vLUm5q`, mint `2dMrDNKSEitb3hgjZJkXizoyRQ4bBKYbUkXyWoKnpump`.

- Reserve `$114.4146` → liquidity 18, LOW-LIQ
- 4 unique traders in h1 (27 buys, 24 sells) → traders 14, FEW-TRADERS
- GT score `19.740…` → GT 14, GT&lt;40
- Mint authority `no`, freeze authority `no` → 0 and 0
- `is_honeypot` `unknown` → 0
- Holder count `null` → 2
- Developer holding `0.0%`, top-10 distribution `null` → 0

Old rubric: **48** (elevated): 18+14+14+0+0+0+2+0. New rubric: the token's launchpad details say `completed: false` and the reserve is $114, so pool type 0 + thin curve reserve 40 = **40** (elevated). The same response already reported an h1 price change of `-94.881`. That number is not inside the 48. The fixtures are in `tests/fixtures/` and `tests/test_parse.py` locks this score.

## Survival

A pool is stored the moment this process first sees it. Two checkpoints are scheduled from that timestamp, not from the pool's on-chain creation time: **1h** and **24h**.

| Class | Rule |
| --- | --- |
| rugged | Liquidity is at or below 10% of the first sighting, or the checkpoint price is at or below 10% of the first sighting (down 90% or more). |
| dead | Liquidity is at or below 30% and above 10%, and the price rule did not fire. |
| alive | Liquidity is still above 30%, and price, when it could be read, is above 10%. |
| unknown | Liquidity could not be compared, and price did not hit the rugged rule. Unknown rows are left out of the percentages. |

Each cycle handles due rechecks first, before looking for new pools. Due checks are read oldest first, up to 30 pools per `pools/multi` call, and batches keep going until nothing is due or the cycle's recheck time budget (45 seconds) is spent. `checked_at` and `lag_seconds` are taken right after the `pools/multi` response arrives. If rechecks are still overdue after that, new pools from the new-pools feed are stored as a random sample (5 per cycle) and scoring waits for the next cycle. Each check records `checked_at` and `lag_seconds`, so how late a recheck ran can be measured. Stretches with no collector progress (a stopped process or a paused machine) are recorded in `collector_gaps`.

The price used is the OHLCV close of the candle that covers the checkpoint (`minute` aggregated by 5 for the 1h check, `hour` aggregated by 1 for the 24h check). If that candle is missing, the live pool price is used. A wick down 90% is mentioned and does not by itself change the class. Liquidity is the live reserve at recheck time, because historical reserves are not on the OHLCV endpoint. A recheck more than 20 minutes late says how late it was. Rolling h1 volume is stored beside the first sighting and is not part of the class.

Headline rates use the new-pools feed only: of the pools with a completed check, the share that are dead, the share that are rugged, and (once at least five scored rechecks exist) the Pearson correlation between the initial score and a failed outcome (dead or rugged). Megafilter discoveries are counted in their own block when a Pro key is set. Trending pools are listed and rechecked but left out of the rates, because that feed is already a selected set.

Until a checkpoint comes due, the dashboard says so. It does not fill those cards with example percentages.

## How Coingecko API is used

Paths below are relative to the active base URL.

| Endpoint | When it is called | What it is for |
| --- | --- | --- |
| `GET /networks/solana/new_pools` | Every cycle, pages 1 and 2, with `include=base_token,quote_token,dex` | Discover the newest Solana pools. This is the survival cohort. Keyless, Demo, and Pro. |
| `GET /networks/solana/trending_pools` | Every third cycle, same `include` | A second list, tagged `trending` and excluded from the survival rates. Keyless, Demo, and Pro. |
| `GET /networks/solana/tokens/{address}/info` | Once per new token, then cached | GT score and breakdown, mint and freeze authority, `is_honeypot`, holder count, top-10 distribution, developer holding, NSFW flag, launchpad details. Keyless, Demo, and Pro. |
| `GET /networks/solana/pools/multi/{addresses}` | When a 1h or 24h checkpoint is due | Current reserve, price, and h1 volume versus the first sighting. Keyless, Demo, and Pro. |
| `GET /networks/solana/pools/{pool}/ohlcv/{timeframe}` | On those same checkpoints, up to four pools a cycle | Checkpoint price. `before_timestamp` is the due time so the candle covers the checkpoint rather than "right now" if the process was late. `currency=usd`. Keyless, Demo, and Pro. |
| `GET /pools/megafilter` | Every fifth cycle, **only if `COINGECKO_API_KEY` is set** | Pro/Analyst. `networks=solana`, `sort=pool_created_at_desc`, `pool_created_hour_max=6`, `reserve_in_usd_min=5000`. Pools found only here are tagged `megafilter` and tallied separately from the new-pools rates. |
| `GET /networks/solana/tokens/{address}/top_holders` | **Pro key only**, and only when developer holding or the largest holder is missing | Analyst/Pro beta. `holders=10`. A label matching dev, deployer, creator, or team supplies the developer share. The largest `percentage` supplies the top holder. |
| `GET /networks/solana/tokens/{address}/holders_chart` | **Pro key only**, and only when the token-info holder count is null | Analyst/Pro beta. `days=7`. The latest count fills holders. |

Keyless base: `https://api.geckoterminal.com/api/v2` with `Accept: application/json;version=20230203` and no API key. The client keeps keyless traffic at 12 calls per minute with at least 5 seconds between calls, under the published guidance of about 30 per minute. A 429 waits at least 20 seconds (or `Retry-After` when that is longer), retries the same call once, and then the cycle stops asking for more token info until the next pass. 5xx responses are retried with a short backoff. Redirects are not followed. A 401 or 403 on a Pro-only path pauses the rest of those paths for the session. Token info that 404s twice is scored with the fields we do have. Other token-info failures are retried next cycle and do not burn that attempt.

There is no CoinGecko key in this repo and there never was one in its git history. Pro and Demo behavior is covered with a mocked HTTP client in `tests/test_client.py`. The 8-11 Dec 2026 collection behind the numbers above ran with a CoinGecko API key (Pro on-chain endpoints, including megafilter, top holders and the holders chart).

## How Solana is used

Every CoinGecko and GeckoTerminal call in this app is for the `solana` network. Pool addresses and token mints are Solana accounts. The subject token is the pool's base mint, unless that base mint is wrapped SOL, USDC, or USDT, in which case the other side is scored and its price is the one we store.

For each new mint the collector also sends a read-only JSON-RPC `getAccountInfo` (`encoding: base64`, `commitment: confirmed`) to the public mainnet endpoint, or to `SOLANA_RPC_URL`. The account owner must be the SPL Token program (`TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA`) or Token-2022 (`TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb`). The first 82 bytes are the mint header: a 4-byte COption and 32-byte mint authority, then supply, decimals, and a 4-byte COption and 32-byte freeze authority. Token-2022 extensions sit after that header and are not interpreted. If the RPC read fails, the score uses GeckoTerminal's `mint_authority` and `freeze_authority` strings and says the chain read is missing.

Version 1 does not build, sign, or submit Solana transactions. Nothing is swapped, quoted, or sent to a wallet.

## Layout

- `radar/scoring.py` — the rubric
- `radar/survival.py` — alive / dead / rugged / unknown
- `radar/collector.py` — discovery, scoring, checkpoints
- `radar/client.py` — keyless, Demo, and Pro HTTP
- `radar/solana_mint.py` — mint-account parse and RPC read
- `radar/server.py` and `radar/static/index.html` — the dashboard
- `data/radar.db` — created at runtime, not committed

## License

MIT. See `LICENSE`. Not financial advice.
