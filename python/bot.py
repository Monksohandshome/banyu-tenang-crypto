"""Banyu Tenang Crypto - live crypto perp bot for predicted-crypto-week-02.

Scoring is annualized MPPM(gamma=10) over UTC daily splits, so the bot is
built around the day, not the week: a daily bracket locks a good day and
cuts a bad one, and sizing is volatility-parity across a small perp basket
so no single coin dominates the daily return.

  * Universe: ZEC/BTC/ETH/SOL/XRP USD perpetuals on predicted.gg (paper).
  * Signal per coin from Hyperliquid public 1h candles: EMA12 vs EMA48 gap
    blended with 24h and 6h returns. Weak/noisy trend = flat for that coin.
  * Size: inverse-volatility (vol-parity) weights, scaled by trend
    strength, gross cap 1.6x equity, per-coin cap 0.45x. One order never
    opens/adds more than 20% of equity (venue cap is 25%); larger deltas
    are tranched across the 20-minute cron runs. Leverage stays <=5x by
    construction (gross 1.6x max, margin is a fraction of that).
  * Daily bracket (UTC): +1.2% day equity -> flatten and lock the day;
    -1.0% day equity -> flatten and halt for the rest of the day. A fresh
    bracket starts each UTC day from that day's first observed equity.
  * Funding running hard against a position halves its target.
  * Final 3h before the deadline everything flattens to lock the split.
Every race order is tagged mf1.<commit8>.<n>. Stdlib only; HTTP via curl.
State (order counter, day bracket) lives in BOT_STATE_FILE outside the repo.

Env: CT_API_KEY, MF_COMMIT8 (or RACE_COMMIT8), BOT_STATE_FILE,
     optional PREDICTED_API_URL, DRY_RUN=1 (print targets, place nothing).
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import pathlib
import re
import subprocess
import sys
import time

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
KEY = os.environ.get("CT_API_KEY", "")
COMMIT8 = (os.environ.get("MF_COMMIT8") or os.environ.get("RACE_COMMIT8", "")).lower()
STATE_FILE = pathlib.Path(os.environ.get("BOT_STATE_FILE", "bot-state.json"))
DRY = os.environ.get("DRY_RUN") == "1"
DEADLINE = dt.datetime(2027, 1, 4, 21, 54, tzinfo=dt.timezone.utc)  # 5 Jan 04:54 WIB
UA = "banyu-tenang-crypto/1.0"
CACHE_FILE = STATE_FILE.parent / "market-cache.json"
HL_LAST = [0.0]
COINS = ("ZEC", "BTC", "ETH", "SOL", "XRP")
GROSS_CAP = 1.6
COIN_CAP = 0.45
ORDER_CAP_FRAC = 0.20
REBALANCE_FRAC = 0.015
DAY_PROFIT_LOCK = 0.012
DAY_LOSS_HALT = -0.010


def log(msg: str) -> None:
    print(f"[{dt.datetime.now(dt.timezone.utc).isoformat()}] {msg}", flush=True)


def http(url: str, data=None, auth: bool = False):
    if "hyperliquid" in url:
        for attempt, wait in enumerate((0, 15, 45)):
            if wait:
                log(f"hyperliquid retry {attempt} after {wait}s backoff")
                time.sleep(wait)
            gap = 2.0 - (time.time() - HL_LAST[0])
            if gap > 0:
                time.sleep(gap)
            HL_LAST[0] = time.time()
            try:
                return _http_once(url, data=data, auth=auth)
            except RuntimeError as exc:
                if "HTTP 429" not in str(exc) or attempt == 2:
                    raise
    return _http_once(url, data=data, auth=auth)


def _http_once(url: str, data=None, auth: bool = False):
    cmd = ["curl", "-sS", "-m", "60", "-H", f"User-Agent: {UA}",
           "-H", "Accept: application/json", "-w", "\n%{http_code}"]
    if auth:
        cmd += ["-H", f"Authorization: Bearer {KEY}"]
    if data is not None:
        cmd += ["-H", "Content-Type: application/json", "-d", json.dumps(data)]
    cmd.append(url)
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    if out.returncode != 0:
        raise RuntimeError(f"curl {url}: {out.stderr[:200]}")
    body, _, code = out.stdout.rpartition("\n")
    if not code.startswith("2"):
        raise RuntimeError(f"HTTP {code} {url}: {body[:300]}")
    return json.loads(body) if body.strip() else {}


def api(path: str, data=None):
    return http(API + path, data=data, auth=True)


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"seq": 0, "runs": 0, "day": None, "day_start_equity": None,
            "day_locked": False}


def save_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, indent=1))


def ema(values: list[float], span: int) -> float:
    k = 2.0 / (span + 1)
    out = values[0]
    for v in values[1:]:
        out = v * k + out * (1 - k)
    return out


def _market_view_fresh() -> dict:
    """Per-coin price, trend score, hourly vol and funding from Hyperliquid."""
    now_ms = int(time.time() * 1000)
    meta, ctxs = http("https://api.hyperliquid.xyz/info", {"type": "metaAndAssetCtxs"})
    index = {a["name"]: i for i, a in enumerate(meta["universe"])}
    view = {}
    for coin in COINS:
        candles = http("https://api.hyperliquid.xyz/info", {
            "type": "candleSnapshot",
            "req": {"coin": coin, "interval": "1h",
                    "startTime": now_ms - 96 * 3600 * 1000, "endTime": now_ms}})
        closes = [float(c["c"]) for c in candles if float(c["c"]) > 0]
        if len(closes) < 50:
            continue
        price = closes[-1]
        gap = (ema(closes, 12) - ema(closes, 48)) / price
        ret24 = price / closes[-25] - 1
        ret6 = price / closes[-7] - 1
        rets = [math.log(closes[i] / closes[i - 1])
                for i in range(len(closes) - 48, len(closes))]
        mean = sum(rets) / len(rets)
        vol = math.sqrt(sum((r - mean) ** 2 for r in rets) / len(rets)) or 0.004
        funding = float(ctxs[index[coin]]["funding"]) if coin in index else 0.0
        view[coin] = {"price": price, "score": gap + 0.35 * ret24 + 0.25 * ret6,
                      "vol": vol, "funding": funding}
    return view


def market_view() -> dict:
    try:
        view = _market_view_fresh()
    except RuntimeError as exc:
        if CACHE_FILE.exists():
            cached = json.loads(CACHE_FILE.read_text())
            age = time.time() - cached.get("ts", 0)
            if age < 4 * 3600:
                log(f"market fetch failed ({exc}); using cache age {age/60:.0f}m")
                return cached["view"]
        raise
    if view:
        CACHE_FILE.write_text(json.dumps({"ts": time.time(), "view": view}))
    return view


def target_fracs(view: dict) -> dict:
    """Signed equity fractions, vol-parity weighted, gross-capped.

    Trend strength sets the total gross actually used (weak basket = small
    book); inverse vol splits that gross so each coin contributes similar
    daily variance. Funding against the trend halves that coin.
    """
    active = {}
    for coin, v in view.items():
        if abs(v["score"]) < 0.002:
            continue
        weight = 1.0 / max(v["vol"], 0.0015)
        if (v["score"] > 0 and v["funding"] > 0.00008) or \
           (v["score"] < 0 and v["funding"] < -0.00008):
            weight *= 0.5
        active[coin] = (v, weight)
    if not active:
        return {}
    strength = min(1.0, sum(abs(v["score"]) for v, _ in active.values()) / 0.06)
    gross = GROSS_CAP * (0.35 + 0.65 * strength)
    total_w = sum(w for _, w in active.values())
    fracs = {}
    for coin, (v, w) in active.items():
        frac = min(COIN_CAP, gross * w / total_w)
        fracs[coin] = math.copysign(frac, v["score"])
    used = sum(abs(f) for f in fracs.values())
    if used > GROSS_CAP:
        fracs = {c: f * GROSS_CAP / used for c, f in fracs.items()}
    # One-way basket is one correlated bet, not five: shave it.
    signs = {1 if f > 0 else -1 for f in fracs.values() if f}
    if len(signs) == 1 and len(fracs) > 1:
        fracs = {c: f * 0.85 for c, f in fracs.items()}
    return fracs


def place(state: dict, symbol: str, side: str, notional: float) -> None:
    state["seq"] += 1
    payload = {"client_order_id": f"mf1.{COMMIT8}.{state['seq']}", "symbol": symbol,
               "asset_class": "crypto", "side": side, "type": "market",
               "notional": f"{notional:.2f}", "time_in_force": "gtc"}
    if DRY:
        log(f"DRY {payload}")
        return
    accepted = api("/v1/orders", data=payload)
    order = accepted.get("order", {})
    log(f"{side} {symbol} notional={notional:.0f} id={payload['client_order_id']} "
        f"status={order.get('status')} filled={order.get('filled_qty')} "
        f"avg={order.get('avg_fill_price')} fees={order.get('fees')}")


def main() -> int:
    if not KEY or not re.fullmatch(r"[0-9a-f]{8}", COMMIT8):
        print("CT_API_KEY and MF_COMMIT8 (8 hex) are required", file=sys.stderr)
        return 2
    state = load_state()
    state["runs"] += 1
    now = dt.datetime.now(dt.timezone.utc)
    account = api("/v1/account")
    equity = float(account["equity"])

    today = now.date().isoformat()
    if state.get("day") != today:
        state["day"] = today
        state["day_start_equity"] = equity
        state["day_locked"] = False
    day_start = float(state["day_start_equity"] or equity)
    day_ret = equity / day_start - 1 if day_start else 0.0
    log(f"run {state['runs']} equity={equity:.2f} day={today} "
        f"day_ret={day_ret:+.4%} fees={account.get('fees_total')} "
        f"funding={account.get('funding_total')}")

    positions = {}
    for p in api("/v1/positions").get("items", []):
        if str(p["symbol"]).endswith("-PERP.HYPERLIQUID"):
            positions[p["symbol"]] = float(p.get("qty") or 0)
    view = market_view()
    if not view:
        log("no market view; holding")
        save_state(state)
        return 0

    flatten = now > DEADLINE - dt.timedelta(hours=3)
    if day_ret >= DAY_PROFIT_LOCK and not state["day_locked"]:
        state["day_locked"] = True
        log(f"daily profit lock {day_ret:+.2%}: flattening, done for {today}")
    if day_ret <= DAY_LOSS_HALT and not state["day_locked"]:
        state["day_locked"] = True
        log(f"daily loss halt {day_ret:+.2%}: flattening, done for {today}")
    locked = bool(state["day_locked"])

    fracs = {} if (flatten or locked) else target_fracs(view)
    targets = {}
    for coin, v in view.items():
        targets[f"{coin}-PERP.HYPERLIQUID"] = (fracs.get(coin, 0.0) * equity, v)

    planned = []
    for symbol, (target, v) in sorted(targets.items()):
        current = positions.get(symbol, 0.0) * v["price"]
        delta = target - current
        log(f"{symbol} px={v['price']:.4f} score={v['score']:+.4f} vol={v['vol']:.4f} "
            f"funding={v['funding']:+.6f} current={current:+.0f} target={target:+.0f}")
        sign_flip = current != 0 and target != 0 and (current > 0) != (target > 0)
        if abs(delta) < equity * REBALANCE_FRAC and not sign_flip and target != 0:
            continue
        if abs(delta) < 50:
            continue
        # Tranche: one order opens/adds at most ORDER_CAP_FRAC of equity;
        # closing a position may use the full delta in one order.
        closing = target == 0 or (current != 0 and abs(target) < abs(current)
                                  and (current > 0) == (target > 0))
        if not closing:
            delta = math.copysign(min(abs(delta), equity * ORDER_CAP_FRAC), delta)
        planned.append((symbol, delta))

    # Largest gap first: if a run dies mid-loop (feed/API hiccup), the book
    # has still moved closest to target. Flattening keeps every exit.
    planned.sort(key=lambda item: abs(item[1]), reverse=True)
    placed = 0
    for symbol, delta in planned:
        try:
            place(state, symbol, "buy" if delta > 0 else "sell", abs(delta))
            placed += 1
        except RuntimeError as exc:
            log(f"order refused {symbol}: {exc}")
    log(f"placed {placed} orders; flatten={flatten} locked={locked}")
    save_state(state)

    if not DRY and placed:
        time.sleep(15)
        fills = api("/v1/fills?limit=100").get("items", [])
        acct = api("/v1/account")
        log(f"fills visible={len(fills)} equity={acct['equity']} "
            f"fees_total={acct.get('fees_total')} funding_total={acct.get('funding_total')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
