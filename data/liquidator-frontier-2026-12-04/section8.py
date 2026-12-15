#!/usr/bin/env python3
"""Reproduces every figure of §8 (cbBTC/USDC on Base, 4 Dec 2026, 22:40-23:30 UTC) from the CSVs in this folder.
Needs only pandas and numpy:  python section8.py"""
import json
from pathlib import Path
import numpy as np, pandas as pd

HERE = Path(__file__).resolve().parent
LIF = 1 / (1 - 0.3 * (1 - 0.86))                 # 1.043841
SIG = 1 - 1 / LIF                                # sigma* = 4.20%
ts = lambda s: pd.to_datetime(s, utc=True).dt.tz_localize(None)

L = pd.read_csv(HERE / "liquidations.csv"); L["t"] = ts(L.time_utc)
E = pd.read_csv(HERE / "sigma_by_tx.csv");  E["t"] = ts(E.time_utc)
F = pd.read_csv(HERE / "btc_usd_feed.csv")
M = pd.read_csv(HERE / "pool_minutes.csv"); M["t"] = ts(M.minute_utc); M = M.set_index("t")


def feed(t):
    """Chainlink BTC/USD as the market read it at time t: the last round readable at or before t. The feed is a
    Chainlink SVR DualAggregator: a round is readable at once if bought at auction, otherwise ~31 s after its timestamp."""
    u = (pd.to_datetime(pd.Series(t)) - pd.Timestamp(0)) // pd.Timedelta("1s")
    return F.btc_usd.to_numpy()[np.searchsorted(F.readable_unix.to_numpy(), u.to_numpy(), side="right") - 1]


def feed_at_block(b):
    return F.btc_usd.to_numpy()[np.searchsorted(F.readable_block.to_numpy(), np.asarray(b), side="right") - 1]


print(f"LIF = {LIF:.6f}   sigma* = {SIG:.4%}")
print(f"window: {len(L)} liquidations, {L.position.nunique()} positions, ${L.repaid_usdc.sum()/1e6:.1f}M repaid")

# Table 3: realised sigma by route
def summ(g):
    return pd.Series({"txs": len(g), "repaid_M": g.repaid_usdc.sum() / 1e6, "median": g.sigma_hat.median(),
                      "p99": g.sigma_hat.quantile(.99), "max": g.sigma_hat.max(), "over": int((g.sigma_hat > SIG + 1e-6).sum())})
t3 = pd.concat([E.groupby("route").apply(summ, include_groups=False), summ(E).to_frame("all").T])
print("\nTable 3\n", t3.round(4).to_string())

# Table 4: where the transactions sat
bins = [-1, .03, .035, .04, SIG + 1e-6, 1]
E["bin"] = pd.cut(E.sigma_hat, bins, labels=["below 3%", "3-3.5%", "3.5-4%", "4%-sigma*", "above sigma*"])
t4 = E.groupby("bin", observed=False).agg(txs=("sigma_hat", "size"), repaid=("repaid_usdc", "sum"))
t4["tx_share"] = t4.txs / t4.txs.sum(); t4["usd_share"] = t4.repaid / t4.repaid.sum()
print("\nTable 4\n", t4[["txs", "tx_share", "usd_share"]].round(3).to_string())
near = E.sigma_hat > SIG - .005
print(f"within 50 bp of sigma*: {near.mean():.1%} of txs, {E.repaid_usdc[near].sum()/E.repaid_usdc.sum():.1%} of repaid")
print(f"median margin LIF(1-sigma)-1 = {LIF*(1-E.sigma_hat.median())-1:.2%}")

# size: no sizing against the frontier
E["q"] = pd.qcut(E.repaid_usdc, 5, labels=False)
rho = np.corrcoef(E.repaid_usdc.rank(), E.sigma_hat.rank())[0, 1]
print("median sigma by size quintile:", E.groupby("q").sigma_hat.median().round(4).tolist(), f"  Spearman {rho:.2f}")

# positions worked in pieces
n = L.groupby("position").size(); multi = n[n >= 2].index
share = L[L.position.isin(multi)].repaid_usdc.sum() / L.repaid_usdc.sum()
gaps = L[L.position.isin(multi)].sort_values("t").groupby("position").t.diff().dropna().dt.total_seconds()
same = L.groupby(["position", "block"]).size()
print(f"\npositions liquidated more than once: {len(multi)}, {share:.0%} of repaid; interval median {gaps.median():.0f}s "
      f"(IQR {gaps.quantile(.25):.0f}-{gaps.quantile(.75):.0f}s); same-block repeats {int((same > 1).sum())}")

# the oracle's clock
lag = F.readable_unix - F.unix; auct = F.released_at_auction
print(f"\nBTC/USD rounds 21:00-24:00: {len(F)}; readable after {lag[~auct].median():.0f}s median when not bought "
      f"({(~auct).sum()}), within {lag[auct].max():.0f}s when bought at auction ({auct.sum()}, {F.time_utc[auct].min()[11:19]}-{F.time_utc[auct].max()[11:19]})")
L["feed"] = feed_at_block(L.block)
m = np.abs(L.seizure_price_usd / L.feed - 1) < 1e-5
print(f"seizure price = oracle read in the liquidation's block: {L.repaid_usdc[m].sum()/L.repaid_usdc.sum():.2%} of repaid")
rel = L.block.isin(F.readable_block[auct])
print(f"liquidations in the block a bought round became readable: {rel.sum()}, ${L.repaid_usdc[rel].sum()/1e6:.1f}M")

# the lulls: liquidatable debt left untouched
win = lambda a, z: M[(M.index >= a) & (M.index < z)]
def rate(a, z):
    x = L[(L.t >= a) & (L.t < z)].repaid_usdc.sum() / 1e6; m = (pd.Timestamp(z) - pd.Timestamp(a)).total_seconds() / 60
    return x, x / m
for a, z in (("2026-12-04 22:48", "2026-12-04 22:51"), ("2026-12-04 23:08:05", "2026-12-04 23:12"), ("2026-12-04 23:08", "2026-12-04 23:12")):
    lull_max = feed(pd.date_range(a, z, freq="1s")).max()
    nxt = L[(L.t >= z) & (L.t < pd.Timestamp(z) + pd.Timedelta("15min"))]
    ok = nxt[(nxt.seizure_price_usd >= lull_max) & (nxt.feed >= lull_max)]
    g = win(pd.Timestamp(a).floor('min'), z).gap_readable_pct
    print(f"\nlull {a[11:]}-{z[11:]}: pool closes {g.max():.1f}% to {g.min():.1f}% vs oracle; repaid ${rate(a, z)[0]:.2f}M; "
          f"oracle max in lull {lull_max:.0f}")
    print(f"  liquidated in the next 15 min at a seizure price and feed >= that max: {ok.position.nunique()} positions, ${ok.repaid_usdc.sum()/1e6:.2f}M")
for lab, a, z in (("before lull B", "2026-12-04 23:03", "2026-12-04 23:07"), ("after lull A", "2026-12-04 22:51", "2026-12-04 22:54"),
                  ("after lull B", "2026-12-04 23:13", "2026-12-04 23:24")):
    g = win(pd.Timestamp(a).floor('min'), z).gap_readable_pct; x, r = rate(a, z)
    print(f"{lab}: ${x:.2f}M, ${r:.2f}M/min, pool closes {g.max():.1f}% to {g.min():.1f}% (mean {g.mean():.1f}%)")
print("wave of 22:47: $%.1fM; pool close 22:49 %.1f%%, low %.1f%%; close 22:53 %.1f%%" % (
    rate("2026-12-04 22:47", "2026-12-04 22:48")[0], M.gap_readable_pct["2026-12-04 22:49"], M.gap_low_readable_pct["2026-12-04 22:49"], M.gap_readable_pct["2026-12-04 22:53"]))

# depth quoted end to end on 10 Dec
print("\ndepth within sigma*, 10 Dec 2026:")
for d in json.loads((HERE / "depth_2026-12-10.json").read_text()):
    if d["sell"] == "cbBTC": print(f"  {d['path']:<38} {d['sellable']:>8.1f} cbBTC  ~${d['sellable']*d['price']/1e6:.1f}M")
