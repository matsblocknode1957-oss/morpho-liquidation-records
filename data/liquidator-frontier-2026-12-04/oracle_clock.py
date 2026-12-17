#!/usr/bin/env python3
"""When could the market read each Chainlink BTC/USD round on Base?

The feed is an SVR DualAggregator: AnswerUpdated is emitted when a round lands, but the market's proxy
returns it at once only if it was bought at auction, otherwise about 31 s after its timestamp. For each
round between two blocks, this finds the first block at which the proxy's latestRoundData returns it
(or a later round), by bisection. Needs an archive Base RPC:

    BASE_RPC_URL=... python oracle_clock.py 66137000 66192300 > rounds.csv
"""
import json, os, sys, time, urllib.request

URL = os.environ["BASE_RPC_URL"]
PROXY = "0x64c911996D3c6aC71f9b455B1E8E7266BcbD848F"      # the proxy MorphoChainlinkOracleV2 reads
AGG = "0xe5ec87a39445b8D5b751b116802A53C5ae7e9Df1"        # DualAggregator behind it in December 2026
ANSWER_UPDATED = "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f"


def rpc(method, params):
    for k in range(5):
        try:
            req = urllib.request.Request(URL, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(),
                                         {"Content-Type": "application/json"})
            r = json.load(urllib.request.urlopen(req, timeout=30))
            if "error" in r:
                raise RuntimeError(r["error"])
            return r["result"]
        except Exception:
            time.sleep(1 + k)
    raise SystemExit("RPC failed")


def proxy_round(b):                       # aggregator round id the proxy returns at block b
    r = rpc("eth_call", [{"to": PROXY, "data": "0xfeaf968c"}, hex(b)])
    return int(r[2:66], 16) & ((1 << 64) - 1)


b0, b1 = int(sys.argv[1]), int(sys.argv[2])
logs = [l for a in range(b0, b1 + 1, 5000)
        for l in rpc("eth_getLogs", [{"address": AGG, "fromBlock": hex(a), "toBlock": hex(min(a + 4999, b1)), "topics": [ANSWER_UPDATED]}])]
print("round_answer,updated_at,event_block,readable_block,readable_unix")
for l in logs:
    eb, ans, rid, upd = int(l["blockNumber"], 16), int(l["topics"][1], 16), int(l["topics"][2], 16), int(l["data"][2:66], 16)
    if proxy_round(eb) >= rid:
        rb = eb
    else:
        lo, hi = eb, eb + 400             # readable no later than 80 s after the event
        while hi - lo > 1:
            m = (lo + hi) // 2
            lo, hi = (lo, m) if proxy_round(m) >= rid else (m, hi)
        rb = hi
    ts = int(rpc("eth_getBlockByNumber", [hex(rb), False])["timestamp"], 16)
    print(f"{ans},{upd},{eb},{rb},{ts}", flush=True)
