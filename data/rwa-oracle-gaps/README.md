# RWA oracle vs market gaps

Signed gap between where tokenised stocks and gold trade on-chain and the oracle price a lender reads. `gap = token price / oracle − 1` (%). Negative means the tokens trade below the oracle. Same sign and daily summary style as `data/oracle-vs-pool/`. Own format, so `tools/validate_records.py` skips this folder.

## Files

| File | Coverage |
|---|---|
| `arbitrum-readings.csv` | Every 15 minutes from 17 Nov 2026: NVDA, TSLA, SPY, AAPL (from 28 Nov), gold, against Chainlink feeds on Arbitrum One |
| `arbitrum-daily.csv` | One row per asset per UTC day |
| `solana-readings.csv` | Every 15 minutes from 4 Dec 2026: NVDAx, SPYx, TSLAx, QQQx, against Kamino Scope "Checked" prices on Solana |
| `solana-daily.csv` | One row per asset per UTC day, plus `readings_oracle_frozen` |

## Columns

Readings: `chain`, `asset`, `reading_utc`, `token_price_usd`, `oracle_usd`, `oracle_feed` (feed name; Arbitrum includes the proxy address), `gap_pct`, `oracle_age_s` (seconds since the oracle's last update), `market_open`; Solana adds `oracle_frozen`.

Daily: `readings`, `gap_min_pct`, `gap_p05_pct`, `gap_median_pct`, `gap_p95_pct`, `gap_max_pct`, `readings_below_100bps`, `readings_above_100bps` (gap beyond −1% / +1%), `readings_market_closed`, `oracle_age_max_s`; Solana adds `readings_oracle_frozen`. Counts are readings, not minutes (one reading = 15 minutes).

## Method and caveats

- **Arbitrum token price:** volume-weighted median across every issuer's token for the asset, from CoinMarketCap's RWA quotes. Perpetuals, zero-volume rows, stale prices and unit mismatches are excluded; gold tokens priced per gram are converted to troy ounces. Token volume is CMC's rolling 24-hour figure.
- **Solana token price:** CoinGecko on-chain data, every Solana pool holding the xStock with at least $50k liquidity, liquidity-weighted.
- **Kamino's timestamp stays fresh even when its value does not move.** `oracle_frozen` marks readings where Kamino's value was unchanged for 8+ readings while tokens moved more than 0.5%. Read `oracle_age_s` for Solana with that in mind.
- `market_open` uses an NYSE calendar with holidays and early closes (gold has its own schedule).
- This is a price gap, not an exit price: tokenised-stock markets are thin, and volume or liquidity weighting is not depth. QQQ is Solana-only because there is no Chainlink QQQ feed on Arbitrum.
- Produced by `scripts/export-oracle-gaps.mjs` in the RWA Watch (Arbitrum) and RWA Watch Solana projects.

Contributed by @mat (FintechCheck). CC BY 4.0, like the rest of `data/`.
