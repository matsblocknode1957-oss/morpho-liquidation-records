# Morpho Liquidation Episode Records

A shared, open dataset of liquidation-episode records across Morpho markets on multiple chains. The goal is to build a comparable, reproducible record of how liquidations unfold — seizure size, collateral disposal routes, pool depth relative to the bonus line, and price recovery — so that researchers and protocol contributors can study liquidation dynamics across chains side by side. Base chain data is contributed by one collaborator; Arbitrum and Ethereum data by another; all records follow the same schema defined in [SCHEMA.md](SCHEMA.md).

## How to contribute

1. Read [SCHEMA.md](SCHEMA.md) (v0.3) carefully, paying attention to the method notes and field conventions.
2. Prepare one CSV file per market per chain. The file must have a header row exactly matching the field names in SCHEMA.md, in the same order as [data/TEMPLATE.csv](data/TEMPLATE.csv).
3. Place the file under `data/<chain>/` (e.g. `data/base/wsteth-usdc.csv`).
4. Check it: `python tools/validate_records.py data/<chain>/<file>.csv` (Python 3.10+, no dependencies). No output means the file is fine.
5. Open a pull request with a short description of the market, the date range covered, and the reference price source used.

## Data directories

| Path | Chain |
|---|---|
| `data/base/` | Base |
| `data/arbitrum/` | Arbitrum One |
| `data/ethereum/` | Ethereum mainnet |
| `data/rwa-oracle-gaps/` | Cross-chain RWA oracle gap observations |
| `data/resupply/` | Per-transaction rows behind `pledged_back_usd` and off-pool refinances (own format, see its README) |
| `data/oracle-vs-pool/` | Pool price vs market oracle, per minute and per day (own format, see its README) |
| `data/liquidator-frontier-2026-12-04/` | cbBTC/USDC on Base, 4 Dec 2026: liquidations, realised slippage, the oracle's readable clock and the pause test behind *The Liquidator's Frontier* §8 (own format, see its README) |

## Contributors

- @Dimanoshe (Morpho forum) — Base
- @mat (Morpho forum) · [matsblocknode1957-oss](https://github.com/matsblocknode1957-oss) (FintechCheck) — Arbitrum, Ethereum, RWA oracle gaps
- @9992D (SigmaLabs) — Base pool price vs market oracle, 4 Dec 2026 tables from *The Liquidator's Frontier*
- @Darkjacob (Morpho forum) · [wuhuplus-svg](https://github.com/wuhuplus-svg) — Base B20 RWA oracle gaps and NYSE closure baselines

## Licence

Data files (`data/`) are released under [Creative Commons Attribution 4.0 International (CC BY 4.0)](LICENSE). Any code in this repository is released under the [MIT License](LICENSE).