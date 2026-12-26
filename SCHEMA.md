# Morpho Liquidation Episode Record Schema — v0.3

**Changelog:**
- v0.3 (10 Dec 2026): recovery rule, field conventions and validation, from the first Base contribution. Credit: @Dimanoshe.
- v0.2 — depth timing rule: measure at the block before the first liquidation (@Dimanoshe).

One row per liquidation episode. An episode is a sequence of liquidation transactions in the same market, where no two consecutive transactions are separated by more than `gap_minutes` (default 15).

## Fields

| Field | Description | Unit / Values |
|---|---|---|
| `chain` | Blockchain network where the market lives | string — e.g. `base`, `arbitrum`, `ethereum` |
| `market_id` | Morpho market identifier (bytes32 or human-readable slug) | string |
| `collateral_symbol` | Ticker of the collateral asset | string — e.g. `wstETH` |
| `loan_symbol` | Ticker of the loan (borrowed) asset | string — e.g. `USDC` |
| `sell_incentive_pts` | Morpho liquidation incentive for this market at the time of the episode | % — e.g. `1.0` means 1 % |
| `episode_start_utc` | UTC timestamp of the first liquidation transaction in the episode | ISO 8601 datetime |
| `episode_end_utc` | UTC timestamp of the last liquidation transaction in the episode | ISO 8601 datetime |
| `gap_minutes` | Inactivity gap used to split this episode from adjacent ones | minutes — default `15`; `5` and `60` also permitted |
| `liquidation_count` | Number of on-chain liquidation transactions in the episode | integer count |
| `seized_usd` | Total USD value of collateral seized across the episode | USD |
| `repaid_usd` | Total USD value of debt repaid by liquidators across the episode | USD |
| `bad_debt_usd` | Shortfall where seized collateral was insufficient to cover repaid debt; 0 if none | USD |
| `max_single_seizure_usd` | USD value of the largest individual liquidation transaction in the episode | USD |
| `sold_pools_same_tx_usd` | Seized collateral sold into on-chain liquidity pools within the same transaction as the seizure | USD |
| `sold_pools_later_usd` | Seized collateral sold into on-chain pools in a later transaction (same or different block) | USD |
| `sold_offpool_same_tx_usd` | Seized collateral disposed of off-pool (e.g. OTC, intent-based, CEX bridge) within the seizing transaction | USD |
| `offpool_price_vs_ref_pct` | Off-pool sale price as a percentage of the reference price at episode start; blank if no off-pool sales | % — e.g. `99.2` |
| `pledged_back_usd` | Seized collateral re-deposited as collateral rather than sold; 0 if none observed | USD |
| `peak_discount_1k_pct` | Largest observed discount on a $1 000 collateral sale versus the reference price during the episode | % — positive means selling below reference |
| `depth_to_bonus_usd` | On-chain pool depth (USD) from the reference price down to reference × (1 − sell_incentive_pts/100); measured at the block immediately before the episode's first liquidation, so post-shock pool drain does not make the episode look worse than it was | USD |
| `depth_measured_at_utc` | Timestamp of the depth measurement (block immediately before the episode's first liquidation) | ISO 8601 UTC datetime |
| `clears` | Whether `depth_to_bonus_usd` ≥ `max_single_seizure_usd`; a rough indicator that a rational liquidator could have sold the largest single seizure without exceeding the bonus | boolean — `true` / `false` |
| `reference_price_source` | Data source and resolution used as the reference price | string — e.g. `Coinbase 1-minute candles` |
| `recovery_status` | Whether the reference price recovered above its close in the minute just before the episode's first liquidation | `recovered` / `not_recovered` / `unknown` |
| `recovered_within_min` | Minutes from `episode_end_utc` until the reference price closed back above the pre-episode threshold; a guide, not a bound (see Recovery); required when `recovered`, blank otherwise | minutes |
| `observed_until_utc` | UTC timestamp through which recovery was monitored; required when `not_recovered`; blank when `recovered` | ISO 8601 datetime |
| `notes` | Free-text annotations: unusual circumstances, data gaps, caveats | string |

## Field conventions

- **Times:** ISO 8601 UTC with seconds and a `Z` suffix, e.g. `2026-11-08T21:48:03Z`. The offset form `+00:00` is also accepted.
- **`liquidation_count`** counts transactions, not `Liquidate` events. One transaction can contain several `Liquidate` events; put the event count in `notes`.
- **`max_single_seizure_usd`** is the USD value of the largest seizure in a single transaction. `clears` is `true` when `depth_to_bonus_usd` ≥ `max_single_seizure_usd`.
- **`depth_measured_at_utc`** is the block just before the first liquidation of the episode. On chains where blocks share a second (e.g. Base) it can equal `episode_start_utc`.
- **`offpool_price_vs_ref_pct`** is measured against the reference close just before the episode, using the fills where the payment was found; give the covered amount in `notes`. Leave blank if there were no off-pool sales.
- **Sale buckets** track pool sales up to a stated time (give it in `notes`). Collateral moved to other addresses or kept is left out of the buckets; give the difference in `notes`. Because sales and seizures can be priced at different minutes, the buckets may exceed `seized_usd` by up to 1%, and the difference can be slightly negative.
- **Episodes:** two liquidations in the same market belong to the same episode if they are no more than `gap_minutes` apart. One file = one market on one chain.

## Method notes

**Episode splitting.** Transactions are grouped into episodes by inactivity gap. The default gap is 15 minutes; 5 and 60 minutes are also permitted and must be recorded in `gap_minutes`. When comparing episodes across contributors, verify that `gap_minutes` values match.

**Depth measurement.** `depth_to_bonus_usd` measures on-chain pool depth from the reference price down to the bonus line (reference × (1 − sell_incentive_pts/100)). It is compared against `max_single_seizure_usd` — the largest single seizure — not the episode total, because a liquidator cannot usually aggregate the entire episode into one sell order. Depth is measured just before the first liquidation of the episode. Pools typically recovered within 1–20 minutes after a shock in the Base cbXRP sample, so later readings understate available depth.

**Sales split by venue and timing.** Seized collateral is recorded in four non-overlapping buckets: sold into pools in the same transaction (`sold_pools_same_tx_usd`), sold into pools later (`sold_pools_later_usd`), disposed of off-pool in the same transaction (`sold_offpool_same_tx_usd`), and re-pledged (`pledged_back_usd`). These buckets should sum to `seized_usd` minus any retained or untracked collateral.

**Recovery.** The recovery threshold is the reference price close in the minute just before the first liquidation of the episode. "Recovered" means the reference price closes back above that level after the episode ends. `recovered_within_min` is the number of minutes from `episode_end_utc` until that close, and is a guide, not a bound: the threshold is a reference price, while positions are liquidated at the market oracle's price, which can be higher. If sampling coarsens after the first hour (e.g. switching to 5-minute candles), note this in `notes`. `not_recovered` means the reference price did not return to the pre-episode level by `observed_until_utc`, which is then required. When `recovery_status` is `recovered`, `recovered_within_min` is required and `observed_until_utc` must be blank. When `recovery_status` is `not_recovered` or `unknown`, `recovered_within_min` must be blank.

**Unknown counterparties.** When the destination of seized collateral cannot be identified, the amount is left unallocated and noted in `notes`. Unknown counterparties are never guessed or attributed.

## Validation

Every data file must pass `python tools/validate_records.py data/<chain>/<file>.csv` (no output means OK) before a pull request is opened. `data/rwa-oracle-gaps/` uses its own format and is not checked by this tool.
