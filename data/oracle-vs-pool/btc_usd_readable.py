"""For each BTC/USD round on Base between two times, find the first block at which the market's
proxy (what MorphoChainlinkOracleV2.price() reads) returns it. Prints CSV to stdout.

  BASE_RPC_URL=... python btc_usd_readable.py FROM_BLOCK TO_BLOCK > rounds.csv

base-btc-usd-rounds-2026-12-02_06.csv was built from blocks 64,893,122 to 67,056,122."""
import os, json, sys, time, urllib.request
URL = os.environ["BASE_RPC_URL"]  # an archive Base RPC
PROXY = "0x64c911996D3c6aC71f9b455B1E8E7266BcbD848F"
AGG = "0xe5ec87a39445b8D5b751b116802A53C5ae7e9Df1"
ANS = "0x0559884fd3a460db3073b7fc896cc77986f16e378210ded43186175bf646fc5f"  # AnswerUpdated
def rpc(method, params):
    for k in range(10):
        try:
            req = urllib.request.Request(URL, json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode(), {"Content-Type": "application/json"})
            r = json.load(urllib.request.urlopen(req, timeout=30)); time.sleep(0.08)
            if "error" in r: raise RuntimeError(r["error"].get("message", "rpc error"))
            return r["result"]
        except Exception as e:
            time.sleep(min(2 ** k, 60))
    raise SystemExit("rpc failed")
def proxy_round(b):
    r = rpc("eth_call", [{"to": PROXY, "data": "0xfeaf968c"}, hex(b)])
    return int(r[2:66], 16), int(r[66:130], 16)  # roundId, answer
def ts(b): return int(rpc("eth_getBlockByNumber", [hex(b), False])["timestamp"], 16)
b0, b1 = int(sys.argv[1]), int(sys.argv[2])
logs = [l for a in range(b0, b1 + 1, 5000)
        for l in rpc("eth_getLogs", [{"address": AGG, "fromBlock": hex(a), "toBlock": hex(min(a + 4999, b1)), "topics": [ANS]}])]
if "--no-header" not in sys.argv: print("round_answer,updated_at,event_block,readable_block,readable_unix")
for l in logs:
    eb = int(l["blockNumber"], 16); ans = int(l["topics"][1], 16); rid = int(l["topics"][2], 16); upd = int(l["data"][2:66], 16)
    lo, hi = eb, eb + 400          # readable no later than 80 s after the event
    seen = lambda b: proxy_round(b)[0] & ((1 << 64) - 1) >= rid
    if seen(lo): rb = lo
    else:
        while hi - lo > 1:
            m = (lo + hi) // 2
            if seen(m): hi = m
            else: lo = m
        rb = hi
    print(f"{ans},{upd},{eb},{rb},{ts(rb)}", flush=True)  # readable = first block whose proxy round >= this round
