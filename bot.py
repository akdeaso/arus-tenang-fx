"""Arus Tenang FX - live paper forex bot for predicted-forex-week-01.

Strategy (winner of an internal 20-candidate tournament scored by
annualized MPPM gamma=10 over rolling 5-split windows on hourly majors):
fade stretched majors. Once per forex trading day (split ends 17:00 New
York), compute the 24h z-score of each pair's hourly closes; pairs with
|z| > 1 are traded against the stretch, equal-weighted to 4x gross.
Intraday latch: flatten and stay flat for the rest of the split once the
day is up +1.2% or down -0.6% of equity (MPPM gamma=10 punishes variance,
so banked, truncated days beat open-ended swings). Flat over the
New Year/weekend close; final flatten before the race cut.

Paper trading only, on predicted.gg. Every race order is tagged
client_order_id = mf1.<commit8>.<n>. Stdlib only.

Env: CT_API_KEY (required), RACE_COMMIT8 (required), BOT_STATE (path),
BOT_CYCLE_SECONDS (default 600), BOT_DRY_RUN=1 to print signals only.
"""
import json
import math
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = os.environ.get("RACE_COMMIT8", "")
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")
CYCLE = int(os.environ.get("BOT_CYCLE_SECONDS", "600"))
DRY = os.environ.get("BOT_DRY_RUN") == "1"

# predicted symbol -> (kraken pair, usd per base unit = price or 1.0)
PAIRS = {
    "EUR-USD.MASSIVE_FX": "EURUSD",
    "GBP-USD.MASSIVE_FX": "GBPUSD",
    "AUD-USD.MASSIVE_FX": "AUDUSD",
    "USD-CAD.MASSIVE_FX": "USDCAD",
    "USD-CHF.MASSIVE_FX": "USDCHF",
}
GROSS = 4.0
PER_PAIR_CAP = 1.25
LOCK = 0.012
STOP = 0.006
SLICE = 0.18  # max notional per order, fraction of equity (cap is 25%)
EQUITY_FLOOR = 92000.0


def log(*a):
    print(datetime.now(timezone.utc).isoformat(), *a, flush=True)


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        API + path, data=data, method=method,
        headers={"Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as e:  # network blip: caller retries next cycle
        log("call error", method, path, repr(e))
        return 0, {}


def kraken_closes(pair):
    url = f"https://api.kraken.com/0/public/OHLC?pair={pair}&interval=60"
    with urllib.request.urlopen(url, timeout=30) as r:
        j = json.loads(r.read().decode())
    rows = list(j["result"].values())[0]
    return [float(x[4]) for x in rows]


def signals():
    """Return {symbol: (weight_sign, z, price)} for active pairs."""
    out = {}
    for sym, kp in PAIRS.items():
        closes = kraken_closes(kp)
        window, last = closes[-25:-1], closes[-1]
        sd = statistics.pstdev(window)
        z = (last - statistics.mean(window)) / sd if sd > 0 else 0.0
        out[sym] = (z, last)
        log("signal", sym, "price", last, "z24", round(z, 3))
    active = {s: (-1.0 if z > 0 else 1.0) for s, (z, _) in out.items() if abs(z) > 1.0}
    weights = {}
    if active:
        each = min(GROSS / len(active), PER_PAIR_CAP)
        weights = {s: sign * each for s, sign in active.items()}
    prices = {s: p for s, (_, p) in out.items()}
    return weights, prices


def split_key(now):
    # Forex split ends 17:00 New York = 22:00 UTC (EST in this window).
    return (now - timedelta(hours=22)).date().isoformat()


def market_open(now):
    # Daily rollover pause 21:55-22:15 UTC; New Year/weekend close
    # 2026-12-31 22:00 UTC -> 2027-01-03 22:00 UTC; race cut 2027-01-04 22:00 UTC.
    if datetime(2026, 12, 31, 22, 0, tzinfo=timezone.utc) <= now < datetime(2027, 1, 3, 22, 0, tzinfo=timezone.utc):
        return False
    if now >= datetime(2027, 1, 4, 21, 55, tzinfo=timezone.utc):
        return False
    mins = now.hour * 60 + now.minute
    if 21 * 60 + 55 <= mins < 22 * 60 + 15:
        return False
    return True


def flatten_window(now):
    # Flatten before the long close and before the final cut.
    if datetime(2026, 12, 31, 21, 20, tzinfo=timezone.utc) <= now < datetime(2026, 12, 31, 21, 55, tzinfo=timezone.utc):
        return True
    if datetime(2027, 1, 4, 21, 20, tzinfo=timezone.utc) <= now < datetime(2027, 1, 4, 21, 55, tzinfo=timezone.utc):
        return True
    return False


def load_state():
    try:
        return json.load(open(STATE_PATH))
    except Exception:
        return {"counter": 0, "split": None, "day_start_equity": None,
                "latched": False, "targets": {}}


def save_state(st):
    tmp = STATE_PATH + ".tmp"
    json.dump(st, open(tmp, "w"), indent=1)
    os.replace(tmp, STATE_PATH)


def positions_notional(prices):
    """{symbol: signed USD notional} from /v1/positions, defensively parsed."""
    status, j = call("GET", "/v1/positions")
    out = {}
    if status != 200 or not isinstance(j, dict) or not isinstance(j.get("items"), list):
        # Unknown positions are NOT flat. Returning {} here made the
        # cycle re-order the full target on top of live positions
        # (2026-12-29 incidents). Signal failure; caller aborts.
        log("positions status", status, json.dumps(j)[:300])
        return None
    for it in j.get("items", []):
        sym = it.get("symbol", "")
        qty = float(it.get("qty", it.get("quantity", 0)) or 0)
        if sym not in PAIRS or qty == 0:
            continue
        base_usd = 1.0 if sym.startswith("USD-") else prices.get(sym, 0.0)
        mv = it.get("market_value", it.get("notional"))
        out[sym] = float(mv) if mv not in (None, "", "0") else qty * base_usd
        if qty < 0 and out[sym] > 0:
            out[sym] = -out[sym]
    return out


def place(sym, delta_usd, price, equity, st):
    """Market order(s) moving position by delta_usd, sliced under the cap."""
    if abs(delta_usd) < 500:
        return
    base_usd = 1.0 if sym.startswith("USD-") else price
    remaining = delta_usd
    while abs(remaining) >= 500:
        chunk = max(-SLICE * equity, min(SLICE * equity, remaining))
        qty = float(int(abs(chunk) / base_usd))  # qty_increment is 1 on MASSIVE_FX
        if qty < 1:
            break
        st["counter"] += 1
        body = {"symbol": sym, "asset_class": "fx",
                "side": "buy" if chunk > 0 else "sell", "type": "market",
                "qty": f"{qty:.4f}", "time_in_force": "gtc",
                "client_order_id": f"mf1.{COMMIT8}.{st['counter']}"}
        if DRY:
            log("DRY order", body)
            remaining -= chunk
            continue
        status, j = call("POST", "/v1/orders", body)
        order = j.get("order", j)
        log("order", status, sym, body["side"], body["qty"],
            "filled", order.get("filled_qty"), "status", order.get("status"),
            "avg", order.get("avg_fill_price", order.get("filled_avg_price")),
            json.dumps(j)[:200] if status not in (200, 201, 202) else "")
        if status not in (200, 201, 202):
            break
        remaining -= chunk
        time.sleep(1)


def cycle(st):
    now = datetime.now(timezone.utc)
    status, acct = call("GET", "/v1/account")
    if status != 200:
        log("account status", status)
        return
    equity = float(acct.get("equity", 0))
    key = split_key(now)
    if st["split"] != key:
        st.update(split=key, day_start_equity=equity, latched=False, targets=None)
        log("new split", key, "equity", equity)
    day_ret = equity / st["day_start_equity"] - 1.0 if st["day_start_equity"] else 0.0
    log("cycle equity", equity, "day_ret", round(day_ret, 5), "latched", st["latched"])

    if equity < EQUITY_FLOOR:
        st["latched"] = True
        targets = {}
    elif flatten_window(now):
        targets = {}
        st["latched"] = True
    elif st["latched"]:
        targets = {}
    elif day_ret >= LOCK or day_ret <= -STOP:
        log("latch triggered day_ret", round(day_ret, 5))
        st["latched"] = True
        targets = {}
    elif st["targets"] is None:
        weights, _ = signals()
        st["targets"] = weights
        targets = weights
        log("targets", targets)
    else:
        targets = st["targets"]

    if not market_open(now):
        log("market closed/pause, holding")
        save_state(st)
        return
    _, prices = signals() if targets else ({}, {s: kraken_closes(p)[-1] for s, p in PAIRS.items()})
    current = positions_notional(prices)
    if current is None:
        log("positions unknown, aborting cycle without orders")
        save_state(st)
        return
    log("positions", {k: round(v) for k, v in current.items()})
    for sym in PAIRS:
        want = targets.get(sym, 0.0) * equity
        place(sym, want - current.get(sym, 0.0), prices[sym], equity, st)
    save_state(st)


def main():
    if not KEY or not COMMIT8:
        print("CT_API_KEY and RACE_COMMIT8 are required", file=sys.stderr)
        return 2
    st = load_state()
    log("start commit8", COMMIT8, "state", st)
    while True:
        try:
            cycle(st)
        except Exception as e:
            log("cycle error", repr(e))
        if os.environ.get("BOT_ONCE") == "1":
            break
        time.sleep(CYCLE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
