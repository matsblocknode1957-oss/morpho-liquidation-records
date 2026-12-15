# Pool price vs market oracle

Signed gap between what an on-chain pool pays for a Morpho market's collateral and what the market's own oracle says the collateral is worth. It is a different format from the episode records, so `tools/validate_records.py` skips this folder.

`gap = pool price / oracle − 1`. Negative means the pool pays less than the oracle: that eats into the liquidator's budget σ\* = 1 − 1/LIF.

## Files

| File | Rows | Coverage |
|---|---|---|
| `base-daily.csv` | one per pool per UTC day | cbBTC pools from 13–14 Sep 2024, cbETH pools from 27 May 2024, all to 9 Dec 2026 |
| `base-minutes-2026-12-02_06.csv` | one per pool per minute with at least one swap | 2 to 6 Dec 2026 |
| `base-btc-usd-rounds-2026-12-02_06.csv` | one per Chainlink BTC/USD round on Base | 1 Dec 23:54 to 6 Dec 2026 23:58 UTC, 4,809 rounds |

Markets and pools (Base):

| Market | LLTV | σ\* | Oracle read by the market | Pools |
|---|---|---|---|---|
| cbBTC/USDC `0x9103c3b4…1836` | 86% | 4.2% | Chainlink BTC/USD | Uniswap v3 cbBTC/USDC 0.05% `0xfbb6…43ef`, Uniswap v3 cbBTC/WETH 0.05% `0x7aea…abd1` |
| cbETH/USDC `0x0ca10126…bf0d` | 77% | 6.9% | Chainlink CBETH/USD | Aerodrome Slipstream cbETH/WETH (tick spacing 1) `0x47ca…7348`, Uniswap v3 cbETH/WETH 0.01% `0xa9da…2a46` |

## Columns

Common to both files: `chain`, `market_id`, `collateral_symbol`, `loan_symbol`, `pool_address`, `pool`, `pool_quote` (the asset the pool pays in), `oracle_feed` (feed and address), `sigma_star_pct`.

`base-daily.csv`:

| Column | Meaning |
|---|---|
| `day_utc` | UTC day |
| `minutes_with_swaps` | minutes with at least one swap in the pool |
| `gap_min_pct`, `gap_p05_pct`, `gap_median_pct`, `gap_p95_pct`, `gap_max_pct` | distribution of the per-minute gap, using the last swap of each minute (%) |
| `gap_low_min_pct` | worst single swap of the day against the oracle (%). It can be a dust swap at an extreme price, so read it next to `gap_min_pct` |
| `minutes_below_100bps`, `minutes_above_100bps` | minutes with the gap beyond −1% / +1% |
| `minutes_below_half_sigma`, `minutes_below_sigma` | minutes with the gap below −σ\*/2 / −σ\* |
| `oracle_age_max_s` | largest age of the oracle answer at the end of a minute with a swap (seconds) |

`base-minutes-2026-12-02_06.csv`:

| Column | Meaning |
|---|---|
| `minute_utc` | start of the minute |
| `swaps` | swaps in the pool that minute |
| `pool_price_usd` | last swap price that minute, in USD (WETH pools: converted at Chainlink ETH/USD) |
| `oracle_usd` | the market oracle's last answer at or before the end of the minute |
| `gap_pct`, `gap_low_pct` | gap at the last swap and at the worst swap that minute (%) |
| `oracle_age_s` | age of the market oracle's answer at the end of the minute (s) |
| `eth_usd_age_s` | age of the ETH/USD answer used for the conversion (s); blank for USDC pools |
| `oracle_readable_usd` | the answer the market could read at the end of the minute: the last round with `readable_unix` at or before it (see *The oracle's clock* below) |
| `gap_readable_pct`, `gap_low_readable_pct` | `gap_pct` and `gap_low_pct` against `oracle_readable_usd` (%) |
| `oracle_readable_age_s` | end of the minute minus the timestamp of the round the market could read (s) |

For cbETH rows the readable columns equal the timestamp ones: CBETH/USD is a plain OCR2 feed, and its proxy returns a round in the block that writes it.

`base-btc-usd-rounds-2026-12-02_06.csv`:

| Column | Meaning |
|---|---|
| `round_utc`, `round_unix` | the round's timestamp (`updatedAt`) |
| `btc_usd` | the round's answer |
| `event_block` | block of the aggregator's `AnswerUpdated` event |
| `readable_block`, `readable_utc`, `readable_unix` | first block at which the market's proxy (`latestRoundData`, what `MorphoChainlinkOracleV2.price()` reads) returned this round or a later one, and that block's time |
| `delay_s` | `readable_unix − round_unix` |
| `released_at_auction` | `delay_s` under 10 s: the round was bought at auction and readable at once |

## Method and caveats

- Prices come from the `Swap` events of each pool (`sqrtPriceX96` after the swap), aggregated per minute. Oracle answers in `oracle_usd` and the daily file come from the feeds' `AnswerUpdated` events on Base, at the round's timestamp; the readable columns come from the proxy, block by block (below).
- **Pools quoted in WETH are converted at the ETH/USD feed. That is not an exit price into USDC.** A liquidator who borrowed USDC must end in USDC. On 4 Dec 2026 between 22:40 and 23:30 UTC, the receipts of 523 liquidating transactions show cbBTC → WETH costing ~0.5% and WETH → USDC ~3% (worst trades near 7%). The two routes therefore cost the same, and the WETH pools here look better than the route a liquidator actually had. All cbETH pools are WETH-quoted, so the cbETH rows carry this caveat throughout.
- Two pools per collateral and no aggregators, so this does not show the best execution available across venues.
- Minutes without a swap have no row. A quiet pool is not a pool at the oracle price.

## The oracle's clock (BTC/USD)

Since 27 August 2026 (block 50,530,334), Chainlink BTC/USD and ETH/USD on Base are SVR feeds (`DualAggregator 1.0.0`; BTC/USD aggregator `0xe5ec87a39445b8d5b751b116802a53c5ae7e9df1`). Each new round is first offered at auction. If someone buys it, the market's proxy returns it at once; if not, only about 31 seconds after the round's timestamp. The aggregator emits `AnswerUpdated` when the round lands, so `oracle_usd` can be one round ahead of what the market could read. Found by Dimanoshe (Underkeel) on the cbBTC/USDC market on 4 Dec 2026.

`readable_block` was found by bisection over Base blocks on the proxy's `latestRoundData`, reading an archive node (`btc_usd_readable.py` in this folder; it needs an archive Base RPC in `BASE_RPC_URL`). The columns were then added to the minute file without changing the existing ones. Over 2–6 December:

- 4,649 of 4,809 rounds became readable 30 to 31 s after their timestamp, never later; 160 were bought at auction and readable within 5 s. None was bought on 2 December; 46, 55, 49 and 10 on the 3rd to the 6th.
- 2,427 of 6,742 cbBTC/USDC minutes and 2,268 of 5,900 cbBTC/WETH minutes change gap, by at most 3.3 and 3.6 points. A minute changes when a round landed in its last 31 seconds without being bought; the change is how far that round moved the price.
- For cbBTC/USDC the counts of minutes beyond −σ\* (16) and beyond −1% (93) do not change; for cbBTC/WETH, minutes beyond −1% go from 13 to 14. The worst minute moves from −12.96% to −13.27% for cbBTC/USDC, and from −2.03% to −2.71% for cbBTC/WETH.

The ETH/USD conversion of the WETH pools keeps the round timestamps: it values the pool's price, it is not what the market reads. `base-daily.csv` also keeps the timestamps throughout; from 27 August 2026 its BTC/USD gaps can be off by a round in fast minutes, as above.

