# cbBTC/USDC on Base, 4 December 2026, 22:40–23:30 UTC

Derived tables behind §8 of *The Liquidator's Frontier* (A. Denny and V. Danos, σ-Labs working paper, 2026; [researchsigmalabs/the-liquidators-frontier](https://github.com/researchsigmalabs/the-liquidators-frontier)), the section that tests the paper's limits on one night of liquidations. Same files as `data/2026-12-04-cbbtc-usdc-base/` in that repository. Own format, so `tools/validate_records.py` skips this folder. The episode records for the same market over 3–5 December are in `data/base/`, and the pool-vs-oracle series for 2–6 December in `data/oracle-vs-pool/`.

`section8.py` reproduces every figure of that section from these tables, with pandas and numpy only:

```
python section8.py
```

Market: Morpho Blue on Base, cbBTC collateral, USDC loan, LLTV 0.86, liquidation cursor 0.3, so LIF = 1.043841 and σ\* = 4.20%. Market id `0x9103c3b4e834476c9a62ea009ba2c884ee42e94e6e314a26f04d312434191836`.

Blocks read: liquidations from 66,168,457 to 66,183,104 (22:41:07–23:29:56 UTC); oracle rounds from 20:58:29 to 23:59:36 UTC, readable between blocks 66,137,822 and 66,192,157.

| File | Rows | What it holds |
|---|---|---|
| `liquidations.csv` | 4,337 | Every `Liquidate` event of the market in the window: time, block, log index, tx, a pseudonymous position id, debt repaid (USDC), collateral seized (cbBTC), and the seizure price the contract used, `repaid × LIF / seized`. |
| `sigma_by_tx.csv` | 465 | The transactions above $10k that sold all the collateral they seized inside the transaction, through pools whose legs we can price. USDC obtained, WETH left over (valued at Chainlink ETH/USD), route, and the realised slippage `sigma_hat = 1 − value / (sold × seizure price)`. |
| `btc_usd_feed.csv` | 207 | Every round of Chainlink BTC/USD on Base (proxy `0x64c911996d3c6ac71f9b455b1e8e7266bcbd848f`), the feed the market reads, 21:00–24:00: the round's timestamp and answer, then the first block, time and unix second at which the market's proxy returned it (`readable_block`, `readable_utc`, `readable_unix`), and whether it was bought at auction (`released_at_auction`). The price the market read at time t is the last round with `readable_unix` ≤ t. See *The oracle's clock* below. |
| `pool_minutes.csv` | 120 | The main cbBTC/USDC pool (Uniswap v3 0.05%, `0xfbb6eed8e7aa03b138556eedaf5d271a5e1e43ef`) minute by minute, 22:00–24:00: last swap price, the oracle at the end of the minute, the gap at the last swap and at the worst swap. `oracle_usd`, `gap_pct` and `gap_low_pct` use rounds at their timestamps; `oracle_readable_usd`, `gap_readable_pct` and `gap_low_readable_pct` use the round the market could read, and are the ones §8 cites. The full series for 2–6 December, and cbETH, is in `data/oracle-vs-pool/`. |
| `depth_2026-12-10.json` | 6 | Depth within σ\* quoted end to end into the loan asset on 10 December 2026 (Uniswap QuoterV2, multi-hop), path by path. Measured six days after the event, so it describes the venue's shape, not the night's depth. |

## How the tables were built

- Liquidations: `Liquidate` events of Morpho Blue on Base, read from an archive node.
- Routes and slippage: the receipts of the 523 liquidating transactions above $10k, decoded leg by leg (Uniswap v3 and Slipstream swaps, Uniswap v2 and Aerodrome v2 swaps, Uniswap v4 PoolManager transfers, WETH withdrawals). A transaction is kept in `sigma_by_tx.csv` when it sold between 99% and 101% of what it seized and every leg is priced; 465 of the 523 qualify, repaying $24.1M.
- Slippage is measured against the price the contract itself seized at, not against an oracle reading matched by timestamp. The seizure price equals the round the market could read in the liquidation's block for 99.99% of the debt repaid in the window.
- Positions are numbered in order of first liquidation (`p0001`, …); addresses are left out, as in the episode records.

## The oracle's clock

The BTC/USD feed on Base is a Chainlink SVR feed (aggregator `0xe5ec87a39445b8d5b751b116802a53c5ae7e9df1`, `DualAggregator 1.0.0`). Each new round is first offered at auction. If someone buys it, the market's proxy returns it at once; if not, only about 31 seconds after the round's timestamp. The aggregator emits `AnswerUpdated` when the round lands, so a table built from those events is up to one round ahead of what the market could read.

`readable_block` is the first block at which the proxy's `latestRoundData` returned the round (or a later one), found by bisection over Base blocks; `oracle_clock.py` in this folder does it (it needs an archive Base RPC). Over 21:00–24:00, 194 of 207 rounds became readable 31 s (median) after their timestamp, and 13 were bought, all between 22:41 and 23:20, readable within 3 s. Liquidations in the very blocks where a bought round became readable repaid $21.3M of the window's $46.7M.

The first draft of the paper's §8 read the oracle at the rounds' timestamps. That moved the start of the second pause: the round timestamped 23:07:34 became readable only at 23:08:05. Counted from 23:08:05 the pause gives 572 positions and $9.3M; counted from 23:08:00 the bound is the previous round and the figure is $4.1M. Found by Dimanoshe (Underkeel) with a block-by-block reading of the oracle; `section8.py` prints both.

## Cross-checks

- Debt repaid in this market over 2–6 December, $325.6M, gives $339.9M seized at LIF; Dimanoshe's independent replay (Underkeel), published in `data/base/`, finds $339.7M.
- Dimanoshe's rerun of the same 465 transactions gives a median σ of 3.96% against 3.93% here, with the same single transaction past σ\*.
- Dimanoshe's rerun of the pause test, with the oracle read at every block, gives the same figures as `section8.py`: 254 positions and $3.65M for the first pause; 572 and $9.27M for the second from 23:08:05, 307 and $4.06M from 23:08:00.

Data files are licensed CC BY 4.0, like the rest of `data/`; `section8.py` and `oracle_clock.py` are MIT, like the rest of the code.
