#!/usr/bin/env python3
"""Build per-closure RWA oracle step & Morpho frontier episode table.

Reads the on-chain readings series in `data/rwa-oracle-gaps/` across up to five
chains:
  - `arbitrum-readings.csv`   (Chainlink Arbitrum One, 15m)
  - `solana-readings.csv`     (Kamino Scope Checked, 15m)
  - `base-readings.csv`       (Coinbase B20 Chainlink NAV, 15m)
  - `susdat-strc-hourly.csv`  (Ethereum sUSDat / STRConPriceOracle, ~1h)
  - `x-layer-readings.csv`    (X Layer xStocks Chainlink, 15m; optional)

Reconciled closure & step specification (aligned with @9992D / Amaury Denny):
  - Closure scope: completed contiguous `market_open == false` runs of at least
    `--min-closure-hours` (default `24.0`, capturing weekend & holiday closures
    while excluding weekday overnights) followed by a `market_open == true`
    reopen. Includes `arbitrum:GOLD` (whose Chainlink `XAU / USD` feed freezes
    for 27–34h plateaus over weekends just like equities), distinguished via
    `asset_class` (`equity`, `commodity`, `preferred_equity`).
  - Whole-closure oracle move (`oracle_move_pct`): percentage change from the
    last live `oracle_usd` before closure (`i - 1`, or `i` if the series begins
    closed) to the first live post-reopen `oracle_usd` at or after `reopen_utc`
    (if the reading at `reopen_utc` is still byte-identical to the pre-closure
    oracle—i.e., feed still frozen at the exact open tick—advances within
    `[reopen_utc .. reopen_utc + post_reopen_hours]` to the first moved live
    reading, falling back to `reopen_utc` if unchanged). Contrasts cumulative
    closure drift (e.g. Arbitrum TSLA `-12.24%` across pre-market + open steps)
    against the single largest consecutive fall (`largest_oracle_step_pct`).
  - Step window & selection (`--step-rule largest-fall`, `--post-reopen-hours 3.0`):
    Scans consecutive live (non-blank) `oracle_usd` readings from the **last
    open reading before closure** (`i - 1`, or `i` if the series begins closed)
    through **3 hours after reopen** (`reopen_utc + 3h`, stopping early if
    `market_open` returns to `false`). Across all non-zero consecutive live
    oracle steps in that window (carrying forward the last live `oracle_usd`
    across reverting readings such as Ethereum `sUSDat`), selects the **largest
    fall** (minimum signed `step_pct = (after / before - 1) * 100`; earliest
    timestamp breaks exact ties). If a synthetic window has only positive steps,
    the smallest positive step is recorded and `beta_ceiling_lltv_pct` stays
    blank. `gap_after_step_pct` is read at the reading that ends the selected
    step.
  - Closed-window trough: `lowest_gap_closed_pct` and `lowest_gap_closed_utc`
    are computed strictly over closed readings (`market_open == false`), falling
    back to `gap_vs_last_oracle_pct` when an oracle reverts (`strcon_oracle_ok
    == false`).

Live Morpho Blue market & LLTV mapping (cursor c = 0.3, LIF cap M = 1.15):
  - Non-Morpho chains (`arbitrum`, `solana`, `base`): by default leave
    `market_id`, `lltv_as_of`, `lltv_pct`, `one_minus_lambda_pct`,
    `sigma_star_pct`, and `beta_pct` blank (`""`) with `lltv_source = none`,
    while always computing the objective `beta_ceiling_lltv_pct` on downside
    steps (`largest_oracle_step_pct < 0`). Pass `--reference-lltv 86` to opt
    into reference-LLTV frontier metrics (`lltv_source = reference_86`).
  - Live Morpho Blue markets (`ethereum:sUSDat` and `x-layer` xStocks): emit
    one row per live listed Morpho market (`--market-mode per-market`, default)
    with its on-chain verified `market_id` (`bytes32`) and `lltv_as_of`
    (`YYYY-MM-DD`). Every `market_id` below was verified via Morpho GraphQL
    (`api.morpho.org/graphql`) and on-chain `MorphoBlue.idToMarketParams(bytes32)`
    on `2026-12-27`:
      * Ethereum (`0xBBBBBbbBBb9cC5e90e3b3Af64bdAF62C37EEFFCb`), collateral
        `sUSDat` (`0xD166337499E176bbC38a1FBd113Ab144e5bd2Df7`): 3 live listed
        markets (`sUSDat/USDC` 91.5%, `sUSDat/USDT` 86%, `sUSDat/AUSD` 86%;
        excludes `PT-sUSDat` which is a distinct Pendle PT collateral token and
        unlisted $0 markets).
      * X Layer (`0xeb00C490E888286357dC5B0a35D37D9260D11Ab5`): live listed
        `USDC` markets for `wSPYx` (86%), `wQQQx` (86%), `wNVDAx` (77%),
        `wTSLAx` (77%), `wSPCXx` (62.5%), plus `wGOOGLx` (77%), `wAAPLx` (77%),
        and `wCRCLx` (62.5%).

README caveat note (for the joint PR):
  - `nyse-closure-gaps.csv` `beta_ceiling_lltv_pct` is an **upper bound** on
    safe LLTV, because on-chain oracle feeds can freeze at a different price or
    time than the official NYSE regular-session close (e.g., Solana `TSLAx`
    stepped `-11.94%` on 7 Dec 2026 vs `-9.70%` on NYSE `TSLA`).
  - Joint PR attribution trailer:
    `Co-authored-by: 9992D <129635385+9992D@users.noreply.github.com>`

Python 3 standard library only. Deterministic, zero network calls.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import sys
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PROTO_OUTPUT = ROOT_DIR / "datasets" / "summary" / "closure-episodes-proto.csv"

# Morpho Blue liquidation incentive parameters (cursor c = 0.3, LIF cap M = 1.15)
MORPHO_CURSOR_C = 0.3
MORPHO_LIF_CAP_M = 1.15
MORPHO_BETA_CAP_THRESHOLD = (MORPHO_LIF_CAP_M - 1.0) * (1.0 / MORPHO_CURSOR_C - 1.0)  # 0.35

LLTV_VERIFIED_AS_OF = "2026-12-27"

# Known readings filenames inside data/rwa-oracle-gaps/
STANDARD_READINGS_FILES: Tuple[Tuple[str, str], ...] = (
    ("arbitrum", "arbitrum-readings.csv"),
    ("solana", "solana-readings.csv"),
    ("base", "base-readings.csv"),
    ("ethereum", "susdat-strc-hourly.csv"),
    ("x-layer", "x-layer-readings.csv"),
)

CHAIN_SORT_ORDER: Dict[str, int] = {
    "arbitrum": 0,
    "solana": 1,
    "base": 2,
    "ethereum": 3,
    "x-layer": 4,
}


@dataclass(frozen=True)
class LiveMorphoMarket:
    """On-chain verified live listed Morpho Blue market metadata."""

    market_id: str
    lltv_pct: float
    lltv_as_of: str = LLTV_VERIFIED_AS_OF
    loan_symbol: str = ""


# Verified via Morpho GraphQL (api.morpho.org/graphql) AND direct on-chain
# MorphoBlue.idToMarketParams(bytes32) on 2026-12-27.
# Ordering per (chain, asset): descending LLTV, then descending live TVL.
LIVE_MORPHO_MARKETS: Dict[Tuple[str, str], Tuple[LiveMorphoMarket, ...]] = {
    ("ethereum", "sUSDat"): (
        LiveMorphoMarket(
            market_id="0x3c4a46caa1a56d375228b3bac4c744ff858e387c78e59c54ccfb32e251d00320",
            lltv_pct=91.5,
            loan_symbol="USDC",
        ),
        LiveMorphoMarket(
            market_id="0x9c714afc680250b6f9ecf759bf1c66ae36830a883194017453c9cb9c123d901f",
            lltv_pct=86.0,
            loan_symbol="USDT",
        ),
        LiveMorphoMarket(
            market_id="0x582fdc4176da0ab5c65e086603ab9ecd9188e889e16efef6e35854cf14e15065",
            lltv_pct=86.0,
            loan_symbol="AUSD",
        ),
    ),
    ("x-layer", "wSPYx"): (
        LiveMorphoMarket(
            market_id="0xdfd1a7454eb7ae5dbbd4399f35e0207255ab479b3ceaf42cd6ec5cf2cbb8ddcc",
            lltv_pct=86.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wQQQx"): (
        LiveMorphoMarket(
            market_id="0x0c852bb690ec939c27ca6771de584d47e97b47a4a988526a739821fc529da9c2",
            lltv_pct=86.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wNVDAx"): (
        LiveMorphoMarket(
            market_id="0x0c19a193032b01e2ecee6a0a35e9be9a905a78c52f24a56c6a2f64bd2e0b5601",
            lltv_pct=77.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wTSLAx"): (
        LiveMorphoMarket(
            market_id="0x4c9f59cd117fa58cc1e708deee2dd9ef08bdb537f870b1e61e5cfa2419a11445",
            lltv_pct=77.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wSPCXx"): (
        LiveMorphoMarket(
            market_id="0x97ea32e1a52fc99d2a6beb5659ffccb38f5cfc14286de3ca90f09cdfb3814ccf",
            lltv_pct=62.5,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wGOOGLx"): (
        LiveMorphoMarket(
            market_id="0xeb1d5993406983798777f691ad975422e9ada82f85cc13a1c3d6584416933b5d",
            lltv_pct=77.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wAAPLx"): (
        LiveMorphoMarket(
            market_id="0xcb1b79c79585050c0bec1b084f755d27dbe70dc7015a6f9b41191519f8026c61",
            lltv_pct=77.0,
            loan_symbol="USDC",
        ),
    ),
    ("x-layer", "wCRCLx"): (
        LiveMorphoMarket(
            market_id="0x22cc0f265a4a093b5c128dce91f5e339f4492740fde9ba8883998a6307b729ac",
            lltv_pct=62.5,
            loan_symbol="USDC",
        ),
    ),
}

ASSET_CLASS_OVERRIDES: Dict[Tuple[str, str], str] = {
    ("arbitrum", "GOLD"): "commodity",
    ("ethereum", "sUSDat"): "preferred_equity",
}

CSV_COLUMNS: Tuple[str, ...] = (
    "chain",
    "asset",
    "asset_class",
    "closure_start_utc",
    "reopen_utc",
    "closed_hours",
    "readings_closed",
    "oracle_reverts_closed",
    "oracle_before_usd",
    "oracle_after_usd",
    "oracle_move_pct",
    "largest_oracle_step_pct",
    "oracle_step_utc",
    "gap_after_step_pct",
    "lowest_gap_closed_pct",
    "lowest_gap_closed_utc",
    "market_id",
    "lltv_as_of",
    "lltv_pct",
    "lltv_source",
    "one_minus_lambda_pct",
    "sigma_star_pct",
    "beta_pct",
    "beta_ceiling_lltv_pct",
)


def normalize_chain(raw: str) -> str:
    """Normalize chain slugs across registry and local exports."""
    slug = raw.strip().lower()
    if slug == "xlayer":
        return "x-layer"
    return slug


def classify_asset(chain: str, asset: str) -> str:
    """Classify RWA asset into equity, commodity, or preferred_equity."""
    if (chain, asset) in ASSET_CLASS_OVERRIDES:
        return ASSET_CLASS_OVERRIDES[(chain, asset)]
    upper = asset.upper()
    if upper in ("GOLD", "XAU", "PAXG", "XAUT", "SILVER", "XAG"):
        return "commodity"
    if upper == "SUSDAT":
        return "preferred_equity"
    return "equity"


def parse_utc(ts: str) -> dt.datetime:
    """Parse an ISO-8601 UTC timestamp string."""
    clean = ts.strip()
    if clean.endswith("Z"):
        clean = clean[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(clean)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def parse_bool(val: Optional[str]) -> Optional[bool]:
    """Parse CSV boolean strings (`true`/`false`)."""
    if val is None:
        return None
    s = val.strip().lower()
    if s in ("true", "1", "yes"):
        return True
    if s in ("false", "0", "no"):
        return False
    return None


def parse_float(val: Optional[str]) -> Optional[float]:
    """Parse an optional numeric CSV field."""
    if val is None:
        return None
    s = val.strip()
    if not s:
        return None
    return float(s)


def fmt_num(val: Optional[float], decimals: int = 4) -> str:
    """Format an optional float cleanly with stripped trailing zeros."""
    if val is None:
        return ""
    rounded = round(val, decimals)
    if abs(rounded) == 0.0:
        rounded = 0.0
    text = f"{rounded:.{decimals}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def morpho_lif(lltv_pct: float) -> float:
    """Morpho Blue Liquidation Incentive Factor: min(M, 1 / (1 - c*(1 - lambda)))."""
    if not (0.0 < lltv_pct < 100.0):
        raise ValueError(f"lltv_pct must be in (0, 100), got {lltv_pct}")
    lam = lltv_pct / 100.0
    uncapped = 1.0 / (1.0 - MORPHO_CURSOR_C * (1.0 - lam))
    return min(MORPHO_LIF_CAP_M, uncapped)


def morpho_one_minus_lambda_pct(lltv_pct: float) -> float:
    """Equity buffer 1 - lambda in percentage points."""
    if not (0.0 < lltv_pct < 100.0):
        raise ValueError(f"lltv_pct must be in (0, 100), got {lltv_pct}")
    return (1.0 - lltv_pct / 100.0) * 100.0


def morpho_sigma_star_pct(lltv_pct: float) -> float:
    """Liquidator break-even slippage sigma* = 1 - 1 / LIF(lambda), in percent.

    Away from the M = 1.15 cap (lltv > 56.5217%), sigma* = c * (1 - lambda).
    When the cap binds, sigma* = 1 - 1 / M = 13.0435%.
    """
    lif = morpho_lif(lltv_pct)
    return (1.0 - 1.0 / lif) * 100.0


def morpho_beta_pct(lltv_pct: float) -> float:
    """Insolvency / bad-debt drop threshold beta = 1 - lambda * LIF(lambda), in percent."""
    lam = lltv_pct / 100.0
    lif = morpho_lif(lltv_pct)
    return (1.0 - lam * lif) * 100.0


def morpho_beta_ceiling_lltv_pct(step_pct: Optional[float]) -> Optional[float]:
    """Invert beta(lambda) = d for a downside move d = -step_pct / 100 > 0.

    Returns the highest Morpho LLTV (in percent) that remains solvent against a
    single-step downside oracle drop of `step_pct`. Returns None when `step_pct`
    is None or non-negative (>= 0).
    """
    if step_pct is None or step_pct >= 0.0:
        return None
    d = -step_pct / 100.0
    if d >= 1.0:
        return 0.0
    if d < MORPHO_BETA_CAP_THRESHOLD:
        lam_max = (
            (1.0 - MORPHO_CURSOR_C) * (1.0 - d)
            / (1.0 - MORPHO_CURSOR_C * (1.0 - d))
        )
    else:
        lam_max = (1.0 - d) / MORPHO_LIF_CAP_M
    return lam_max * 100.0


def _is_oracle_revert(row: Dict[str, str]) -> bool:
    """Return True if the oracle call reverted or returned no price on this row."""
    ok_flag = parse_bool(row.get("strcon_oracle_ok"))
    if ok_flag is False:
        return True
    if parse_float(row.get("oracle_usd")) is None:
        return True
    return False


def _row_closed_gap_pct(row: Dict[str, str], last_live_oracle: Optional[float]) -> Optional[float]:
    """Extract signed gap (%) during a closed reading, including reverting oracles."""
    gap = parse_float(row.get("gap_pct"))
    if gap is not None:
        return gap
    gap_last = parse_float(row.get("gap_vs_last_oracle_pct"))
    if gap_last is not None:
        return gap_last
    tok = parse_float(row.get("token_price_usd"))
    ref_ora = parse_float(row.get("last_live_oracle_usd")) or last_live_oracle
    if tok is not None and ref_ora is not None and ref_ora > 0.0:
        return (tok / ref_ora - 1.0) * 100.0
    return None


def _row_post_step_gap_pct(row: Dict[str, str], oracle_after: float) -> Optional[float]:
    """Extract signed gap (%) at the reading that ends the selected oracle step."""
    gap = parse_float(row.get("gap_pct"))
    if gap is not None:
        return gap
    tok = parse_float(row.get("token_price_usd"))
    if tok is not None and oracle_after > 0.0:
        return (tok / oracle_after - 1.0) * 100.0
    return None


def _resolve_market_specs(
    chain: str,
    asset: str,
    asset_rows: Sequence[Dict[str, str]],
    market_mode: str,
    reference_lltv_pct: Optional[float],
) -> List[Tuple[str, str, Optional[float], str]]:
    """Return list of (market_id, lltv_as_of, lltv_pct, lltv_source) for a (chain, asset)."""
    live_markets = LIVE_MORPHO_MARKETS.get((chain, asset))
    if live_markets:
        if market_mode == "per-market":
            selected = list(live_markets)
        elif market_mode == "per-lltv-tier":
            seen_tiers: set[float] = set()
            selected = []
            for mk in live_markets:
                if mk.lltv_pct not in seen_tiers:
                    seen_tiers.add(mk.lltv_pct)
                    selected.append(mk)
        else:  # per-closure: tightest live LLTV market
            selected = [live_markets[0]]
        return [(mk.market_id, mk.lltv_as_of, mk.lltv_pct, "live_morpho") for mk in selected]

    # Fallback: if an unmapped readings CSV explicitly supplies `lltv_pct` (e.g., future live market CSV).
    csv_lltvs = sorted(
        {
            val
            for r in asset_rows
            for val in (parse_float(r.get("lltv_pct")),)
            if val is not None and 0.0 < val < 100.0
        },
        reverse=True,
    )
    if csv_lltvs:
        tiers = csv_lltvs[:1] if market_mode == "per-closure" else csv_lltvs
        return [("", LLTV_VERIFIED_AS_OF, tier, "live_morpho") for tier in tiers]

    # Non-Morpho chains (Arbitrum, Solana, Base): blank by default unless reference LLTV opted in.
    if reference_lltv_pct is not None:
        tag = f"reference_{fmt_num(reference_lltv_pct, 4)}"
        return [("", "", reference_lltv_pct, tag)]
    return [("", "", None, "none")]


def extract_episodes_from_rows(
    rows: Iterable[Dict[str, str]],
    *,
    min_closure_hours: float = 24.0,
    post_reopen_hours: float = 3.0,
    step_rule: str = "largest-fall",
    include_open_ended: bool = False,
    market_mode: str = "per-market",
    reference_lltv_pct: Optional[float] = None,
    exclude_assets: Optional[Sequence[str]] = None,
) -> List[Dict[str, str]]:
    """Extract per-closure episode records from an iterable of reading dicts."""
    if market_mode not in ("per-market", "per-lltv-tier", "per-closure"):
        raise ValueError(f"Unsupported market_mode: {market_mode!r}")
    if step_rule not in ("largest-fall", "largest-abs"):
        raise ValueError(f"Unsupported step_rule: {step_rule!r}")
    if reference_lltv_pct is not None and not (0.0 < reference_lltv_pct < 100.0):
        raise ValueError(f"reference_lltv_pct must be in (0, 100), got {reference_lltv_pct}")

    excluded = {a.strip() for a in (exclude_assets or ()) if a.strip()}
    grouped: Dict[Tuple[str, str], List[Tuple[dt.datetime, Dict[str, str]]]] = defaultdict(list)

    for row in rows:
        asset = (row.get("asset") or "").strip()
        if not asset or asset in excluded:
            continue
        chain = normalize_chain(row.get("chain") or "")
        ts_raw = (row.get("reading_utc") or "").strip()
        if not chain or not ts_raw:
            continue
        grouped[(chain, asset)].append((parse_utc(ts_raw), row))

    episodes: List[Dict[str, str]] = []
    post_reopen_seconds = post_reopen_hours * 3600.0

    for (chain, asset), timed_rows in sorted(
        grouped.items(),
        key=lambda item: (CHAIN_SORT_ORDER.get(item[0][0], 99), item[0][0], item[0][1]),
    ):
        timed_rows.sort(key=lambda pair: pair[0])
        times = [pair[0] for pair in timed_rows]
        arows = [pair[1] for pair in timed_rows]
        asset_class = classify_asset(chain, asset)
        market_specs = _resolve_market_specs(
            chain, asset, arows, market_mode, reference_lltv_pct
        )

        n = len(arows)
        i = 0
        while i < n:
            if parse_bool(arows[i].get("market_open")) is not False:
                i += 1
                continue

            j = i
            while j < n and parse_bool(arows[j].get("market_open")) is False:
                j += 1

            has_reopen = j < n and parse_bool(arows[j].get("market_open")) is True
            if not has_reopen and not include_open_ended:
                i = j
                continue

            t_start = times[i]
            t_end = times[j] if has_reopen else times[j - 1]
            closed_hours = (t_end - t_start).total_seconds() / 3600.0
            if closed_hours < min_closure_hours:
                i = j
                continue

            # Closed-window stats strictly over [i, j).
            readings_closed = j - i
            oracle_reverts_closed = 0
            lowest_gap_closed: Optional[float] = None
            lowest_gap_utc = ""

            closed_seed_oracle = parse_float(arows[i].get("oracle_usd"))
            if closed_seed_oracle is None and i > 0:
                closed_seed_oracle = parse_float(arows[i - 1].get("oracle_usd"))
            if closed_seed_oracle is None:
                closed_seed_oracle = parse_float(arows[i].get("last_live_oracle_usd"))
            running_oracle = closed_seed_oracle

            for k in range(i, j):
                row_k = arows[k]
                ora_k = parse_float(row_k.get("oracle_usd"))
                if _is_oracle_revert(row_k):
                    oracle_reverts_closed += 1
                elif ora_k is not None and ora_k > 0.0:
                    running_oracle = ora_k

                gap_k = _row_closed_gap_pct(row_k, running_oracle)
                if gap_k is not None and (lowest_gap_closed is None or gap_k < lowest_gap_closed):
                    lowest_gap_closed = gap_k
                    lowest_gap_utc = row_k["reading_utc"].strip()

            # Step window: from the last open reading before closure (i - 1, if
            # present) through reopen_utc + post_reopen_hours (stopping early if
            # market closes again after reopen).
            step_start_idx = (i - 1) if i > 0 else i
            oracle_start = parse_float(arows[step_start_idx].get("oracle_usd"))
            if oracle_start is None:
                oracle_start = parse_float(arows[step_start_idx].get("last_live_oracle_usd"))

            # Whole-closure oracle move: oracle_start -> first live post-reopen
            # oracle reading (advancing within post_reopen_hours if reopen_utc
            # itself is still frozen at oracle_start).
            oracle_move_pct: Optional[float] = None
            if has_reopen and oracle_start is not None and oracle_start > 0.0:
                first_reopen_ora: Optional[float] = None
                first_moved_ora: Optional[float] = None
                m_idx = j
                while m_idx < n:
                    if m_idx > j:
                        if parse_bool(arows[m_idx].get("market_open")) is False:
                            break
                        if (times[m_idx] - times[j]).total_seconds() > post_reopen_seconds:
                            break
                    ora_m = parse_float(arows[m_idx].get("oracle_usd"))
                    if ora_m is not None and ora_m > 0.0:
                        if first_reopen_ora is None:
                            first_reopen_ora = ora_m
                        if first_moved_ora is None and ora_m != oracle_start:
                            first_moved_ora = ora_m
                            break
                    m_idx += 1
                oracle_end = first_moved_ora if first_moved_ora is not None else first_reopen_ora
                if oracle_end is not None:
                    oracle_move_pct = (oracle_end / oracle_start - 1.0) * 100.0

            last_live_oracle = oracle_start

            best_step_pct: Optional[float] = None
            best_oracle_before: Optional[float] = None
            best_oracle_after: Optional[float] = None
            best_step_utc = ""
            best_gap_after_step: Optional[float] = None

            k = step_start_idx + 1
            while k < n:
                if has_reopen:
                    if k > j:
                        if parse_bool(arows[k].get("market_open")) is False:
                            break
                        if (times[k] - times[j]).total_seconds() > post_reopen_seconds:
                            break
                else:
                    if k >= j:
                        break

                row_k = arows[k]
                ora_k = parse_float(row_k.get("oracle_usd"))
                if ora_k is not None and ora_k > 0.0:
                    if last_live_oracle is not None and last_live_oracle > 0.0 and ora_k != last_live_oracle:
                        step_pct = (ora_k / last_live_oracle - 1.0) * 100.0
                        if step_rule == "largest-fall":
                            is_better = best_step_pct is None or step_pct < best_step_pct
                        else:
                            is_better = best_step_pct is None or abs(step_pct) > abs(best_step_pct)
                        if is_better:
                            best_step_pct = step_pct
                            best_oracle_before = last_live_oracle
                            best_oracle_after = ora_k
                            best_step_utc = row_k["reading_utc"].strip()
                            best_gap_after_step = _row_post_step_gap_pct(row_k, ora_k)
                    last_live_oracle = ora_k
                k += 1

            beta_ceiling = morpho_beta_ceiling_lltv_pct(best_step_pct)

            for market_id, lltv_as_of, lltv_pct, lltv_source in market_specs:
                if lltv_pct is not None:
                    one_minus_lam = morpho_one_minus_lambda_pct(lltv_pct)
                    sigma_star = morpho_sigma_star_pct(lltv_pct)
                    beta = morpho_beta_pct(lltv_pct)
                else:
                    one_minus_lam = None
                    sigma_star = None
                    beta = None

                episodes.append(
                    {
                        "chain": chain,
                        "asset": asset,
                        "asset_class": asset_class,
                        "closure_start_utc": arows[i]["reading_utc"].strip(),
                        "reopen_utc": arows[j]["reading_utc"].strip() if has_reopen else "",
                        "closed_hours": fmt_num(closed_hours, 2),
                        "readings_closed": str(readings_closed),
                        "oracle_reverts_closed": str(oracle_reverts_closed),
                        "oracle_before_usd": fmt_num(best_oracle_before, 8),
                        "oracle_after_usd": fmt_num(best_oracle_after, 8),
                        "oracle_move_pct": fmt_num(oracle_move_pct, 4),
                        "largest_oracle_step_pct": fmt_num(best_step_pct, 4),
                        "oracle_step_utc": best_step_utc,
                        "gap_after_step_pct": fmt_num(best_gap_after_step, 4),
                        "lowest_gap_closed_pct": fmt_num(lowest_gap_closed, 4),
                        "lowest_gap_closed_utc": lowest_gap_utc,
                        "market_id": market_id,
                        "lltv_as_of": lltv_as_of,
                        "lltv_pct": fmt_num(lltv_pct, 4),
                        "lltv_source": lltv_source,
                        "one_minus_lambda_pct": fmt_num(one_minus_lam, 4),
                        "sigma_star_pct": fmt_num(sigma_star, 4),
                        "beta_pct": fmt_num(beta, 4),
                        "beta_ceiling_lltv_pct": fmt_num(beta_ceiling, 4),
                    }
                )

            i = j

    episodes.sort(
        key=lambda r: (
            CHAIN_SORT_ORDER.get(r["chain"], 99),
            r["chain"],
            r["asset"],
            r["closure_start_utc"],
            -(parse_float(r["lltv_pct"]) or 0.0),
            r["market_id"],
        )
    )
    return episodes


def discover_input_files(
    rwa_dir: Path,
    xlayer_csv: Optional[Path] = None,
) -> List[Tuple[str, Path]]:
    """Locate available readings CSVs across all 5 supported chains."""
    found: List[Tuple[str, Path]] = []
    for chain, filename in STANDARD_READINGS_FILES:
        if chain == "x-layer" and xlayer_csv is not None:
            continue
        candidate = rwa_dir / filename
        if candidate.is_file():
            found.append((chain, candidate))

    if xlayer_csv is not None:
        if not xlayer_csv.is_file():
            raise FileNotFoundError(f"Explicit --xlayer-csv not found: {xlayer_csv}")
        found.append(("x-layer", xlayer_csv))

    return found


def load_csv_rows(path: Path) -> List[Dict[str, str]]:
    """Load all rows from a UTF-8 CSV file."""
    with path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def write_episodes_csv(output_path: Path, episodes: Sequence[Dict[str, str]]) -> None:
    """Write episodes table deterministically with LF line endings."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(CSV_COLUMNS), lineterminator="\n")
        writer.writeheader()
        for row in episodes:
            writer.writerow(row)


def build_closure_episodes(
    rwa_dir: Path,
    output_path: Path,
    *,
    xlayer_csv: Optional[Path] = None,
    min_closure_hours: float = 24.0,
    post_reopen_hours: float = 3.0,
    step_rule: str = "largest-fall",
    include_open_ended: bool = False,
    market_mode: str = "per-market",
    reference_lltv_pct: Optional[float] = None,
    exclude_assets: Optional[Sequence[str]] = None,
) -> Tuple[List[Tuple[str, Path]], List[Dict[str, str]]]:
    """Load readings from disk, build episodes, and write the output CSV."""
    inputs = discover_input_files(rwa_dir, xlayer_csv=xlayer_csv)
    if not inputs:
        raise FileNotFoundError(
            f"No known readings CSVs found in {rwa_dir} "
            f"(expected any of {[f for _, f in STANDARD_READINGS_FILES]})"
        )

    all_rows: List[Dict[str, str]] = []
    for _, path in inputs:
        all_rows.extend(load_csv_rows(path))

    episodes = extract_episodes_from_rows(
        all_rows,
        min_closure_hours=min_closure_hours,
        post_reopen_hours=post_reopen_hours,
        step_rule=step_rule,
        include_open_ended=include_open_ended,
        market_mode=market_mode,
        reference_lltv_pct=reference_lltv_pct,
        exclude_assets=exclude_assets,
    )
    write_episodes_csv(output_path, episodes)
    return inputs, episodes


def _default_rwa_dir() -> Path:
    """Resolve default rwa-oracle-gaps directory without hardcoding usernames."""
    script_dir = Path(__file__).resolve().parent
    if (script_dir / "arbitrum-readings.csv").is_file():
        return script_dir
    sibling = ROOT_DIR.parent / "morpho-liquidation-records" / "data" / "rwa-oracle-gaps"
    if sibling.is_dir():
        return sibling
    return ROOT_DIR / "datasets"


def _default_output_path(rwa_dir: Path) -> Path:
    script_dir = Path(__file__).resolve().parent
    if (script_dir / "arbitrum-readings.csv").is_file():
        return rwa_dir / "closure-episodes.csv"
    return DEFAULT_PROTO_OUTPUT


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Build per-closure RWA oracle step, post-step gap, closed-window "
            "trough, and Morpho Blue frontier table (closure-episodes.csv)."
        )
    )
    parser.add_argument(
        "--rwa-dir",
        type=Path,
        default=None,
        help=(
            "Directory containing *-readings.csv / susdat-strc-hourly.csv "
            "(default: sibling morpho-liquidation-records/data/rwa-oracle-gaps)."
        ),
    )
    parser.add_argument(
        "--xlayer-csv",
        type=Path,
        default=None,
        help="Optional explicit path to x-layer-readings.csv (overrides file in --rwa-dir).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output CSV path (default: datasets/summary/closure-episodes-proto.csv).",
    )
    parser.add_argument(
        "--min-closure-hours",
        type=float,
        default=24.0,
        help="Minimum closure duration in hours (default: 24.0 for weekend/holiday closures).",
    )
    parser.add_argument(
        "--post-reopen-hours",
        type=float,
        default=3.0,
        help=(
            "Hours after reopen_utc included when scanning for the largest "
            "oracle fall from the last open reading before closure (default: 3.0)."
        ),
    )
    parser.add_argument(
        "--step-rule",
        choices=("largest-fall", "largest-abs"),
        default="largest-fall",
        help=(
            "Oracle step selection rule inside [last_open_before_closure .. "
            "reopen + post_reopen_hours] (default: largest-fall)."
        ),
    )
    parser.add_argument(
        "--include-open-ended",
        action="store_true",
        help="Also emit in-progress closures at the tail of a series without a reopen.",
    )
    parser.add_argument(
        "--market-mode",
        choices=("per-market", "per-lltv-tier", "per-closure"),
        default="per-market",
        help=(
            "Row granularity for live Morpho assets with multiple markets such as "
            "Ethereum sUSDat (default: per-market)."
        ),
    )
    parser.add_argument(
        "--reference-lltv",
        type=float,
        default=None,
        help=(
            "Optional reference LLTV percent (e.g. 86) for chains without live "
            "Morpho markets. Default: None (blank lltv/sigma*/beta with lltv_source=none)."
        ),
    )
    parser.add_argument(
        "--exclude-assets",
        type=str,
        default="",
        help="Optional comma-separated asset tickers to exclude (e.g. GOLD).",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress summary output to stdout.",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    rwa_dir = args.rwa_dir if args.rwa_dir is not None else _default_rwa_dir()
    output_path = args.output if args.output is not None else _default_output_path(rwa_dir)
    exclude_assets = [a.strip() for a in args.exclude_assets.split(",") if a.strip()]

    inputs, episodes = build_closure_episodes(
        rwa_dir=rwa_dir,
        output_path=output_path,
        xlayer_csv=args.xlayer_csv,
        min_closure_hours=args.min_closure_hours,
        post_reopen_hours=args.post_reopen_hours,
        step_rule=args.step_rule,
        include_open_ended=args.include_open_ended,
        market_mode=args.market_mode,
        reference_lltv_pct=args.reference_lltv,
        exclude_assets=exclude_assets,
    )

    if not args.quiet:
        unique_closures = {
            (r["chain"], r["asset"], r["closure_start_utc"]) for r in episodes
        }
        by_chain: Dict[str, int] = defaultdict(int)
        for ch, _, _ in unique_closures:
            by_chain[ch] += 1
        step_gaps = [
            float(r["gap_after_step_pct"])
            for r in episodes
            if r["gap_after_step_pct"] != ""
        ]
        min_gap = min(step_gaps) if step_gaps else 0.0
        max_gap = max(step_gaps) if step_gaps else 0.0
        steps = [
            (float(r["largest_oracle_step_pct"]), r["chain"], r["asset"], r["oracle_step_utc"])
            for r in episodes
            if r["largest_oracle_step_pct"] != ""
        ]
        worst_down = min(steps, key=lambda x: x[0]) if steps else None
        print(f"Loaded {len(inputs)} readings file(s) from {rwa_dir}:")
        for chain, path in inputs:
            print(f"  - {chain}: {path.name}")
        print(
            f"Wrote {len(episodes)} rows ({len(unique_closures)} unique closures: "
            + ", ".join(
                f"{ch}={by_chain[ch]}"
                for ch in sorted(by_chain, key=lambda c: CHAIN_SORT_ORDER.get(c, 99))
            )
            + f") -> {output_path}"
        )
        print(
            f"gap_after_step_pct range: [{min_gap:+.4f}%, {max_gap:+.4f}%] "
            f"(max|gap|={max(abs(min_gap), abs(max_gap)):.4f}%)"
        )
        if worst_down is not None:
            print(
                f"Worst downside oracle step: {worst_down[0]:+.4f}% "
                f"({worst_down[1]} {worst_down[2]} @ {worst_down[3]})"
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
