# Re-supply rows

Per-transaction rows behind two numbers in `data/base/cbbtc-usdc.csv` (Base, cbBTC/USDC 86%, 3-5 Dec 2026):

- `liquidator_pledge`: the liquidator's own addresses supplied seized cbBTC back to Morpho within 60 minutes of the
  episode's last liquidation. These rows add up to `pledged_back_usd`: 23 rows, 13,522,557.61 USD.
- `counterparty_refinance`: an off-pool counterparty got the cbBTC in the liquidation transaction and supplied it to
  Morpho in the same transaction. These rows add up to the "(a refinance)" amounts in `notes`: 19 rows,
  14,654,519.33 USD.

Per episode, both add up to the episode file exactly.

| Column | Meaning |
|---|---|
| `episode_start_utc` | Joins to `episode_start_utc` in `data/base/cbbtc-usdc.csv` |
| `time_utc`, `block`, `tx` | The transaction |
| `kind` | `liquidator_pledge` or `counterparty_refinance` |
| `collateral_cbbtc` | Seized cbBTC supplied back (pledge) or handed to the counterparty (refinance) |
| `usd_at_reference` | At the Coinbase BTC-USD 1-minute close of that minute, as in the episode file |

`kind` says who handed the cbBTC to Morpho, not who holds the position. Every `SupplyCollateral` in these 39
transactions goes to the same market and to one of the same two accounts. Three transactions have a row of each kind:
each has two `SupplyCollateral` events, one per account, so nothing is counted twice.
