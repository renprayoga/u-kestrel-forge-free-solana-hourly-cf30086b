"""Adaptive Breadth Rider — Solana hourly bars (72h forward window).

Original causal strategy, no lookahead, fully deterministic:
- Track every symbol's closes from warm-up onward.
- Every 6 bars, score assets by volatility-normalised multi-horizon
  momentum (3/6/12/24h) with an incumbent bonus to cut churn/fees.
- Gross exposure follows market breadth: strong broad uptrend -> up to
  95% across the top 4; weak/no breadth -> mostly cash in the top 1-2,
  which is how it can beat an always-invested buy-and-hold in a falling
  window while still riding a rising one.
- A capitulation ("washout") override adds exposure when the median
  asset is deeply down over 24h but already bouncing over 3h.
- Hourly emergency exit for held assets in free-fall; wide 10%-of-equity
  rebalance band and a 250 bps slippage cap keep fee/impact drag low
  (10 bps fee + 5 bps slippage per side in this harness).
"""
import math
import os
import statistics
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

HISTORY = {}          # symbol -> [close, ...] oldest first
ORDERS_SENT = 0
CHECK_EVERY = 6       # bars between full rebalances
BAND = 0.10           # min rebalance size, fraction of equity
MIN_TRADE_USD = 80.0
MAX_SLIPPAGE_BPS = 250
SCALE = 1_000_000     # quote units per USDC


def ema(values, span):
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def rsi(values, n=14):
    if len(values) <= n:
        return 50.0
    gains = losses = 0.0
    for i in range(-n, 0):
        d = values[i] - values[i - 1]
        gains += max(d, 0.0)
        losses += max(-d, 0.0)
    if losses == 0:
        return 100.0
    return 100.0 - 100.0 / (1.0 + gains / losses)


def analyse(symbol, held):
    cl = HISTORY.get(symbol, [])
    if len(cl) < 25 or cl[-1] <= 0:
        return None
    m3 = cl[-1] / cl[-4] - 1
    m6 = cl[-1] / cl[-7] - 1
    m12 = cl[-1] / cl[-13] - 1
    m24 = cl[-1] / cl[-25] - 1
    rets = [math.log(cl[i] / cl[i - 1]) for i in range(-12, 0) if cl[i - 1] > 0]
    vol = statistics.pstdev(rets) if len(rets) > 2 else 0.01
    score = (m12 + 0.7 * m6 + 0.4 * m24 + 0.5 * m3) / max(vol, 0.004)
    if held:
        score += 0.6  # incumbent bonus: don't rotate on noise, fees are real
    return {
        "score": score,
        "trend": ema(cl[-30:], 8) > ema(cl[-40:], 21) and m12 > 0,
        "m3": m3, "m6": m6, "m12": m12, "m24": m24,
        "dd24": cl[-1] / max(cl[-24:]) - 1,
        "rsi": rsi(cl),
    }


def target_weights(state, info):
    breadth = sum(1 for v in info.values() if v["trend"])
    med12 = statistics.median(v["m12"] for v in info.values())
    med24 = statistics.median(v["m24"] for v in info.values())
    med3 = statistics.median(v["m3"] for v in info.values())
    if breadth >= 5 and med12 > 0.005:
        gross, topk = 0.95, 4
    elif breadth >= 3:
        gross, topk = 0.70, 3
    elif breadth >= 1:
        gross, topk = 0.45, 2
    else:
        gross, topk = 0.22, 1
    if med24 < -0.05 and med3 > 0:  # capitulation already bouncing
        gross = min(0.95, gross + 0.25)
        topk = max(topk, 3)
    ranked = []
    for sym, v in info.items():
        washout = v["m24"] < -0.07 and v["m3"] > 0.002 and v["rsi"] < 45
        if (v["trend"] and v["score"] > 0.2) or washout:
            ranked.append((sym, v["score"] + (1.2 if washout else 0.0)))
    ranked.sort(key=lambda kv: (-kv[1], kv[0]))
    ranked = ranked[:topk]
    if not ranked:
        return {}
    raw = {s: math.exp(max(-1.5, min(1.5, sc * 0.2))) for s, sc in ranked}
    total = sum(raw.values())
    return {s: min(0.245, gross * raw[s] / total) for s, _ in ranked}


def on_batch(state, batch):
    global ORDERS_SENT
    for bar in batch.get("bars", []):
        try:
            HISTORY.setdefault(bar["symbol"], []).append(int(bar["c"]))
        except (KeyError, TypeError, ValueError):
            continue
    if state.warming_up or state.equity <= 0:
        return []
    tradable = state.seq - state.warmup_bars
    held = {s for s, h in state.positions.items()
            if state.value(s, h.qty) > 100 * SCALE}
    info = {}
    for sym in state.symbols:
        a = analyse(sym, sym in held)
        if a:
            info[sym] = a
    if not info:
        return []

    orders = []
    # Hourly emergency exit: a held asset in free-fall leaves now,
    # without waiting for the 6-bar rebalance clock.
    emergency = {s for s in held
                 if s in info and info[s]["dd24"] < -0.08 and info[s]["m6"] < -0.04}
    if tradable % CHECK_EVERY != 0 and not emergency:
        return []
    targets = target_weights(state, info) if tradable % CHECK_EVERY == 0 else {}
    for s in emergency:
        targets.pop(s, None)
        if s in held:
            targets[s] = 0.0

    equity = state.equity
    # Sells first (their proceeds cannot fund same-reply buys anyway).
    for sym in sorted(state.positions):
        h = state.positions[sym]
        cur = state.value(sym, h.qty)
        want = int(targets.get(sym, 0.0) * equity)
        if cur - want > max(MIN_TRADE_USD * SCALE, BAND * equity) and cur > 0:
            frac = min(1.0, (cur - want) / cur)
            qty = int(h.qty * frac)
            if qty > 0:
                orders.append({"side": "sell", "symbol": sym, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
    cash_left = state.cash
    for sym in sorted(targets):
        h = state.positions.get(sym)
        cur = state.value(sym, h.qty) if h else 0
        want = int(targets[sym] * equity)
        if want - cur > max(MIN_TRADE_USD * SCALE, BAND * equity):
            spend = min(want - cur, cash_left * 99 // 100,
                        state.weight_room(sym))
            if spend > SCALE:  # above the 1 USDC minimum notional
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": int(spend),
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash_left -= spend
    # Guardrail insurance: at least 8 trades must fill or the entry ranks
    # below every compliant one. If the window is nearly over (72 bars)
    # and too few orders have gone out, place small buys in the calmest
    # trending names rather than finish non-compliant.
    if tradable >= 54 and ORDERS_SENT + len(orders) < 9 and not orders:
        calm = sorted(info, key=lambda s: -info[s]["score"])[:3]
        for sym in calm:
            if ORDERS_SENT + len(orders) >= 9:
                break
            spend = min(150 * SCALE, cash_left * 99 // 100,
                        state.weight_room(sym))
            if spend > SCALE:
                orders.append({"side": "buy", "symbol": sym,
                               "notional_quote_units": int(spend),
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                cash_left -= spend
    ORDERS_SENT += len(orders)
    return orders[:16]


if __name__ == "__main__":
    makefun_bars.run(on_batch)
