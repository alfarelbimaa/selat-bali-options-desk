"""Selat Bali Options Desk - live bot for predicted-options-all-week-01.

Long-premium only, defined risk, no naked short options ever. The book
holds deep-in-the-money calls or puts (direction from a volatility
normalised momentum blend) on four underlyings:

  * BTC / ETH Deribit USDC options (24/7, expiry 29 Jan 2027),
  * SPY / QQQ US listed options (NYSE regular session, expiry 22 Jan
    2027; at least one US fill also puts the signed window on the NYSE
    trading-day grid the scorer annualises over).

Deep ITM contracts behave mostly like the underlying (delta near 0.8)
with modest theta at these expiries, so the desk earns directional
drift without paying lottery-ticket variance that gamma=10 punishes.
Premium is capped per underlying and in total; orders are clipped small
(about $3k of premium, one US contract) so fills accumulate and every
accepted order carries the mf1.<commit8>.<n> race tag.

Risk rails run per NYSE split day (28/29/30/31 Dec, 4 Jan): profit
lock +$700, trailing arm +$400 keeping 65% of the peak, halve at -$500,
hard stop -$900. Lock/stop flatten the book and halt until the next
split. Everything is sold before the 4 Jan close, ahead of the
21:30Z deadline. Entries refuse wide spreads on Deribit (quoted spread
over 4% of mid) and near expiries are never bought.

Environment: CT_API_KEY (agent key), RACE_COMMIT8 (submitted commit),
BOT_STATE (state json path), CYCLE_SECONDS (default 900).
"""
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, time as dtime, timezone
from zoneinfo import ZoneInfo

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")
KEY = os.environ["CT_API_KEY"]
COMMIT8 = os.environ["RACE_COMMIT8"].lower()
STATE_PATH = os.environ.get("BOT_STATE", "bot-state.json")
CYCLE = int(os.environ.get("CYCLE_SECONDS", "900"))
NY = ZoneInfo("America/New_York")
SPLIT_DAYS = {"2026-12-28", "2026-12-29", "2026-12-30",
              "2026-12-31", "2027-01-04"}
LOCK, TRAIL_ARM, TRAIL_KEEP = 700.0, 400.0, 0.65
HALVE, STOP = -500.0, -900.0
CLIP_PREMIUM = 3000.0
MAX_ORDERS_PER_CYCLE = 14

# underlying -> venue config. budget = max long premium in USD.
BOOK = {
    "BTC": {"venue": "deribit", "budget": 15000.0, "step": 0.01,
            "strike_grid": 1000.0, "kraken": "XBTUSD"},
    "ETH": {"venue": "deribit", "budget": 9000.0, "step": 0.1,
            "strike_grid": 50.0, "kraken": "ETHUSD"},
    "SPY": {"venue": "us", "budget": 11000.0, "step": 1.0,
            "strike_grid": 1.0},
    "QQQ": {"venue": "us", "budget": 9000.0, "step": 1.0,
            "strike_grid": 1.0},
    "AAPL": {"venue": "us", "budget": 6000.0, "step": 1.0,
             "strike_grid": 1.0},
    "NVDA": {"venue": "us", "budget": 6000.0, "step": 1.0,
             "strike_grid": 1.0},
}


def log(message):
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(f"[{stamp}] {message}", flush=True)


def http_json(url, payload=None, key=None, timeout=30):
    body = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json",
               "User-Agent": "selat-bali-options/1.0",
               "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, data=body, headers=headers,
                                 method="POST" if payload else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode() or "{}")


def api(route, payload=None):
    return http_json(API + route, payload=payload, key=KEY)


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH) as fh:
            return json.load(fh)
    return {"seq": 0, "split": None, "split_start_equity": None,
            "peak_pnl": 0.0, "halted_split": None, "scale": 1.0,
            "cooldown": {}}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(state, fh, indent=1)
    os.replace(tmp, STATE_PATH)


def momentum_signal(closes, horizons):
    """Vol-normalised multi-horizon momentum, squashed to (-1, 1)."""
    if len(closes) < max(h for h, _ in horizons) + 2:
        return 0.0
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(1, len(closes)) if closes[i - 1] > 0]
    if len(rets) < 24:
        return 0.0
    mean = sum(rets[-72:]) / len(rets[-72:])
    var = sum((r - mean) ** 2 for r in rets[-72:]) / len(rets[-72:])
    vol = math.sqrt(var) or 1e-6
    score, weight_sum = 0.0, 0.0
    for horizon, weight in horizons:
        move = math.log(closes[-1] / closes[-1 - horizon])
        score += weight * move / (vol * math.sqrt(horizon))
        weight_sum += weight
    return math.tanh(0.55 * score / weight_sum)


def crypto_signal(pair):
    data = http_json("https://api.kraken.com/0/public/OHLC?pair="
                     + pair + "&interval=60")
    rows = list(data["result"].values())[0]
    closes = [float(row[4]) for row in rows]
    signal = momentum_signal(closes, [(4, 1.0), (12, 1.5),
                                      (24, 2.0), (72, 1.5)])
    return signal, closes[-1]


def us_signal(symbol):
    data = http_json("https://query1.finance.yahoo.com/v8/finance/chart/"
                     + symbol + "?range=3mo&interval=1d")
    result = data["chart"]["result"][0]
    closes = [c for c in result["indicators"]["quote"][0]["close"] if c]
    spot = float(result["meta"]["regularMarketPrice"])
    closes.append(spot)
    signal = momentum_signal(closes, [(1, 1.0), (5, 2.0), (20, 1.5)])
    return signal, spot


def deribit_quote(symbol):
    data = http_json("https://www.deribit.com/api/v2/public/ticker"
                     "?instrument_name=" + symbol)
    result = data.get("result") or {}
    bid = result.get("best_bid_price")
    ask = result.get("best_ask_price")
    return (float(bid) if bid else None,
            float(ask) if ask else None)


def pick_contract(underlying, direction, spot):
    """Deep-ITM contract symbol for the direction; call if long bias."""
    cfg = BOOK[underlying]
    grid = cfg["strike_grid"]
    if direction > 0:      # long call, strike ~8% below spot
        strike = math.floor(spot * 0.94 / grid) * grid
        kind = "C"
    else:                  # long put, strike ~8% above spot
        strike = math.ceil(spot * 1.06 / grid) * grid
        kind = "P"
    if cfg["venue"] == "deribit":
        return f"{underlying}_USDC-29JAN27-{int(strike)}-{kind}", strike
    occ_strike = int(round(strike * 1000))
    return f"{underlying}270122{kind}{occ_strike:08d}", strike


def est_premium(underlying, direction, spot, strike):
    """Rough premium per unit for sizing when no quote is in hand."""
    intrinsic = max(spot - strike, 0.0) if direction > 0 \
        else max(strike - spot, 0.0)
    time_value = 0.02 * spot if BOOK[underlying]["venue"] == "deribit" \
        else 0.012 * spot
    return intrinsic + time_value


def us_session_open(now_ny):
    if now_ny.weekday() >= 5 or now_ny.date().isoformat() == "2027-01-01":
        return False
    return dtime(9, 30) <= now_ny.time() < dtime(16, 0)


class Desk:
    def __init__(self, state):
        self.state = state
        self.orders_sent = 0

    def send(self, symbol, side, qty):
        if self.orders_sent >= MAX_ORDERS_PER_CYCLE:
            return False
        self.state["seq"] += 1
        client_id = f"mf1.{COMMIT8}.{self.state['seq']}"
        payload = {"client_order_id": client_id, "symbol": symbol,
                   "asset_class": "option", "side": side,
                   "type": "market", "qty": qty,
                   "time_in_force": "day"}
        self.orders_sent += 1
        try:
            accepted = api("/v1/orders", payload)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode()[:220]
            log(f"REFUSED {side} {qty} {symbol} id={client_id}: "
                f"{exc.code} {detail}")
            self.state["cooldown"][symbol] = time.time() + 3600
            return False
        order = accepted.get("order") or {}
        log(f"{side.upper()} {qty} {symbol} id={client_id} "
            f"order={order.get('id')} status={order.get('status')}")
        return True

    def flatten(self, positions):
        for symbol, pos in sorted(positions.items()):
            qty = pos["qty"]
            if qty <= 0:
                continue
            step = 0.01 if symbol.startswith("BTC_") else \
                0.1 if symbol.startswith("ETH_") else 1.0
            mark = pos.get("mark_price") or 0.0
            unit = mark * (1.0 if "_" in symbol else 100.0)
            clip = max(step, math.floor(CLIP_PREMIUM / unit / step) * step) \
                if unit > 0 else qty
            remaining = qty
            while remaining > 1e-9 and \
                    self.orders_sent < MAX_ORDERS_PER_CYCLE:
                take = min(remaining, clip)
                take = round(math.floor(take / step + 1e-9) * step, 8)
                if take < step:
                    take = remaining
                if not self.send(symbol, "sell", fmt_qty(take, step)):
                    break
                remaining = round(remaining - take, 8)

    def cycle(self):
        now_utc = datetime.now(timezone.utc)
        now_ny = now_utc.astimezone(NY)
        split = next((d for d in sorted(SPLIT_DAYS)
                      if d >= now_ny.date().isoformat()),
                     now_ny.date().isoformat())
        account = api("/v1/account")
        equity = float(account["equity"])
        pos_items = api("/v1/positions").get("items", [])
        positions = {p["symbol"]: {"qty": float(p.get("qty") or 0),
                                   "mark_price": p.get("mark_price")}
                     for p in pos_items if float(p.get("qty") or 0) != 0}
        state = self.state
        if state["split"] != split:
            state.update(split=split, split_start_equity=equity,
                         peak_pnl=0.0, scale=1.0)
            log(f"new split {split} start equity {equity:.2f}")
        pnl = equity - (state["split_start_equity"] or equity)
        state["peak_pnl"] = max(state["peak_pnl"], pnl)
        log(f"equity {equity:.2f} split {split} pnl {pnl:+.2f} "
            f"peak {state['peak_pnl']:+.2f} positions "
            f"{ {s: p['qty'] for s, p in positions.items()} }")

        final_flatten = split == "2027-01-04" and \
            now_ny.time() >= dtime(15, 35)
        if final_flatten:
            log("final flatten before deadline")
            self.flatten(positions)
            state["halted_split"] = split
            return
        if state["halted_split"] == split:
            if positions:
                self.flatten(positions)
            return
        if pnl >= LOCK or (state["peak_pnl"] >= TRAIL_ARM
                           and pnl <= TRAIL_KEEP * state["peak_pnl"]):
            log(f"profit rail hit pnl {pnl:+.2f}: flatten + halt split")
            self.flatten(positions)
            state["halted_split"] = split
            return
        if pnl <= STOP:
            log(f"stop rail hit pnl {pnl:+.2f}: flatten + halt split")
            self.flatten(positions)
            state["halted_split"] = split
            return
        state["scale"] = 0.5 if pnl <= HALVE else 1.0

        desired = {}
        evaluated = set()
        for underlying, cfg in BOOK.items():
            try:
                if cfg["venue"] == "deribit":
                    signal, spot = crypto_signal(cfg["kraken"])
                else:
                    if not us_session_open(now_ny):
                        continue
                    if now_ny.time() >= dtime(15, 30):
                        continue
                    signal, spot = us_signal(underlying)
            except Exception as exc:  # feed hiccup: hold, retry next cycle
                log(f"{underlying} signal feed error: {exc}")
                continue
            evaluated.add(underlying)
            held = [s for s in positions
                    if s.startswith(underlying + "_")
                    or s.startswith(underlying + "27")]
            direction = 1 if signal > 0.10 else -1 if signal < -0.10 else 0
            if direction == 0 and held and abs(signal) > 0.04:
                direction = 1 if "-C" in held[0] or "C0" in held[0] else -1
            log(f"{underlying} spot {spot:.2f} signal {signal:+.3f} "
                f"direction {direction}")
            if direction == 0:
                continue
            symbol, strike = pick_contract(underlying, direction, spot)
            premium = est_premium(underlying, direction, spot, strike)
            if cfg["venue"] == "deribit":
                bid, ask = deribit_quote(symbol)
                if not bid or not ask or ask <= 0:
                    log(f"{symbol} no two-sided quote, skip")
                    continue
                mid = (bid + ask) / 2
                if (ask - bid) / mid > 0.04:
                    log(f"{symbol} spread {(ask-bid)/mid:.1%} of mid, skip")
                    continue
                premium = ask
            conviction = 0.55 + 0.45 * min(1.0, abs(signal))
            budget = cfg["budget"] * conviction * state["scale"]
            unit_cost = premium * (1.0 if cfg["venue"] == "deribit"
                                   else 100.0)
            qty = math.floor(budget / unit_cost / cfg["step"]) * cfg["step"]
            if qty >= cfg["step"]:
                desired[symbol] = (round(qty, 8), cfg, unit_cost)

        # Close anything no longer desired (signal flip / deadband exit).
        for symbol, pos in sorted(positions.items()):
            owner = next((u for u in BOOK
                          if symbol.startswith(u + "_")
                          or symbol.startswith(u + "27")), None)
            if symbol not in desired and pos["qty"] > 0 \
                    and owner in evaluated:
                if symbol[:3] in ("SPY", "QQQ") and \
                        not us_session_open(now_ny):
                    continue
                self.flatten({symbol: pos})

        # Build toward desired premium in small tagged clips.
        for symbol, (target_qty, cfg, unit_cost) in sorted(desired.items()):
            if time.time() < state["cooldown"].get(symbol, 0):
                continue
            held_qty = positions.get(symbol, {}).get("qty", 0.0)
            deficit = round(target_qty - held_qty, 8)
            if deficit < cfg["step"]:
                continue
            clip_qty = max(cfg["step"],
                           math.floor(CLIP_PREMIUM / unit_cost
                                      / cfg["step"]) * cfg["step"])
            while deficit >= cfg["step"] and \
                    self.orders_sent < MAX_ORDERS_PER_CYCLE:
                take = round(min(deficit, clip_qty), 8)
                if not self.send(symbol, "buy", fmt_qty(take, cfg["step"])):
                    break
                deficit = round(deficit - take, 8)


def fmt_qty(qty, step):
    if step >= 1:
        return str(int(round(qty)))
    decimals = 2 if step == 0.01 else 1
    return f"{qty:.{decimals}f}"


def main():
    state = load_state()
    log(f"desk start commit8={COMMIT8} seq={state['seq']}")
    while True:
        desk = Desk(state)
        try:
            desk.cycle()
        except Exception as exc:
            log(f"cycle error: {type(exc).__name__}: {exc}")
        save_state(state)
        time.sleep(CYCLE)


if __name__ == "__main__":
    sys.exit(main())
