"""フォワードテスト：小型株の BNF＋広がり・空き資金は1321（2026-12-06 登録、記録だけの仮想売買）。

バックテスト（scripts/verify_smallcap.py の BNF@Usmall、docs/lessons.md の22回目・L32）と同じルールを、登録日以降だけ毎日記録する。
過去にさかのぼった損益は作らない。バックテストには上場廃止した銘柄がないため、このフォワードで生存者バイアスのない成績を確かめる。

ルール（凍結）:
- 対象（小型株）：直近の月末時点の20日平均売買代金で1001位以下、かつ1千万円以上（config/forward/universe.json の銘柄で順位を付ける）。
- シグナル：その日の終値が25日移動平均（当日を含む）の80%以下（乖離率−20%以下）。直近25日に±45%以上の段差がある銘柄は除く。
- 広がり：シグナルの銘柄数 ÷ 対象の銘柄数 が3%以上の日だけ、翌営業日の寄りで買う。
- 買い：1銘柄＝前日の資産の10%（20日平均売買代金の1%まで）、最大10銘柄、1株単位、20日平均売買代金の多い順。
- 売り：終値が25日移動平均以上に戻ったら翌営業日の寄りで売る。買った日から10営業日目はその日の引けで売る。
- 空き資金は1321で持つ（買うときに寄りで1321を売り、売った代金は寄りで1321を買う。信託報酬・分配金は無視）。
- コスト：個別株は片道0.20%、1321は片道0.02%。値幅制限に張り付いて寄らなかった（高値＝安値）銘柄は約定なしとして記録する。
"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

import pandas as pd

from signalforge.paper.forward_test import JST, fingerprint, good_bar

VERSION = 1
KEY = "bnf_breadth_small"
LABEL = "小型株 BNF＋広がり3%・空き資金は1321"
SLIP = 0.0020
ISLIP = 0.0002
MAX_POS = 10
POS_PCT = 0.10
ADV_CAP = 0.01
KAIRI = -0.20
BREADTH = 0.03
MAX_HOLD = 10
RANK_FROM = 1000
MIN_TURNOVER = 1e7
GLITCH = 0.45
LOOKBACK = 20
INITIAL = 3_000_000.0
BASE = "1321.T"


def rules() -> dict[str, Any]:
    return {"version": VERSION, "initial_cash": INITIAL, "idle": "1321.T (price only)",
            "universe": f"rank > {RANK_FROM} by 20-session avg turnover as of latest month-end, turnover >= {MIN_TURNOVER:.0f}",
            "signal": "close/SMA25(incl. today)-1 <= -0.20; skip names with a >=45% close-to-close move in the last 25 sessions",
            "breadth": f"signals / universe members >= {BREADTH}", "buy": "next open, 10% of prior equity (<= 1% of avg turnover), "
            "max 10, 1-share lots, priority = 20-session avg turnover",
            "sell": "close >= SMA25 -> next open; 10th session after entry -> that close",
            "slippage": SLIP, "idle_slippage": ISLIP, "backtest": "scripts/verify_smallcap.py BNF@Usmall"}


def create_book(now: Any) -> dict[str, Any]:
    return {"schema_version": VERSION, "strategy": KEY, "label": LABEL, "backtest_key": "BNF@Usmall",
            "created_at": now.isoformat(), "start_date": now.astimezone(JST).date().isoformat(),
            "rules": rules(), "rules_hash": fingerprint(rules()),
            "equity_value": INITIAL, "cash": INITIAL, "idle_units": 0.0, "idle_cash": INITIAL, "positions": {}, "pending": [],
            "last_session": None, "decisions": [], "fills": [], "equity": [], "events": [], "issues": [],
            "status": "waiting_for_first_session"}


def _avg_turnover(f: pd.DataFrame, asof: pd.Timestamp) -> float | None:
    g = f.loc[:asof].tail(LOOKBACK)
    if len(g) < LOOKBACK or g.index[-1] != asof:
        return None
    tv = float((g["close"] * g["volume"]).mean())
    return tv if math.isfinite(tv) and tv > 0 else None


def small_universe(frames: dict[str, pd.DataFrame], universe: dict[str, Any], day: str) -> dict[str, float]:
    """直近の月末の20日平均売買代金で1001位以下・1千万円以上（銘柄→売買代金）。"""
    cal = frames[BASE].index
    cal = cal[cal <= pd.Timestamp(day)]
    if len(cal) < 2:
        return {}
    per = cal.to_period("M")
    ends = [cal[i] for i in range(len(cal) - 1) if per[i] != per[i + 1]]
    if not ends:
        return {}
    asof = ends[-1]
    scores = sorted(((tv, t) for t in universe if (f := frames.get(t)) is not None and (tv := _avg_turnover(f, asof)) is not None),
                    reverse=True)
    return {t: tv for k, (tv, t) in enumerate(scores, start=1) if k > RANK_FROM and tv >= MIN_TURNOVER}


def _kairi(f: pd.DataFrame) -> float | None:
    c = f["close"].tail(25)
    if len(c) < 25:
        return None
    sma = float(c.mean())
    return float(c.iloc[-1]) / sma - 1 if sma > 0 else None


def plan_day(frames: dict[str, pd.DataFrame], universe: dict[str, Any], day: str, held: dict[str, Any]) -> dict[str, Any]:
    """その日の引けで決める：保有の売り（25日線回復）と、翌寄りの買い候補・広がり。"""
    exits = []
    for t in held:
        f = frames.get(t)
        if f is None:
            continue
        f = f.loc[:day]
        if len(f) and str(f.index[-1].date()) == day:
            k = _kairi(f)
            if k is not None and k >= 0:
                exits.append(t)
    members = small_universe(frames, universe, day)
    signals = []
    for t in members:
        f = frames[t].loc[:day]
        if len(f) < 27 or str(f.index[-1].date()) != day or not good_bar(f.iloc[-1].to_dict()):
            continue
        k = _kairi(f)
        if k is None or k > KAIRI:
            continue
        moves = f["close"].tail(26).pct_change().abs().dropna()
        if len(moves) and float(moves.max()) >= GLITCH:
            continue
        signals.append({"ticker": t, "close": float(f["close"].iloc[-1]), "kairi": k, "turnover": _avg_turnover(f, f.index[-1]) or 0.0})
    breadth = len(signals) / len(members) if members else 0.0
    signals.sort(key=lambda x: (-x["turnover"], x["ticker"]))
    return {"exits": exits, "signals": signals, "members": len(members), "breadth": breadth}


def advance(original: dict[str, Any], day: str, bars: dict[str, dict[str, float] | None], plan: dict[str, Any] | None,
            now: Any) -> dict[str, Any]:
    """1営業日ぶん進める。bars はその日の生の四本値（raw_bar の形）。plan は最新日だけ渡す（plan_day の結果）。"""
    if original["rules_hash"] != fingerprint(rules()):
        raise ValueError("Forward rules changed; create a new cohort")
    if day <= original["start_date"] or (original["last_session"] and day <= original["last_session"]):
        return deepcopy(original)
    if pd.Timestamp(now) < pd.Timestamp(day + " 16:00", tz=JST):
        raise ValueError("Session has not closed")
    b = deepcopy(original)
    if b["issues"]:
        return b
    base = bars.get(BASE)
    if not good_bar(base):
        b["issues"].append({"date": day, "ticker": BASE, "reason": "missing_base_bar"})
        b["status"] = "needs_review"
        return b
    stamp = now.isoformat()
    io, ic = float(base["open"]), float(base["close"])
    b["idle_units"] *= float(base.get("split") or 1) or 1.0
    if b["last_session"] is None and b["idle_units"] == 0.0:  # 最初の日：寄りで全額1321
        b["idle_units"] = INITIAL / (io * (1 + ISLIP))
        b["fills"].append({"date": day, "ticker": BASE, "side": "buy", "shares": b["idle_units"], "price": io, "fee": INITIAL * ISLIP,
                           "pnl": None, "recorded_at": stamp, "kind": "idle"})
    for t, p in b["positions"].items():
        p["shares"] *= float((bars.get(t) or {}).get("split") or 1) or 1.0
    prev_eq = b["equity_value"]
    open_time = pd.Timestamp(day + " 09:00", tz=JST)

    def idle_buy(amount: float) -> None:
        units = amount / (io * (1 + ISLIP))
        b["idle_units"] += units

    def idle_sell(amount: float) -> None:
        b["idle_units"] -= amount / (io * (1 - ISLIP))

    def sell(t: str, px: float, why: str) -> None:
        p = b["positions"].pop(t)
        proceeds = p["shares"] * px * (1 - SLIP)
        idle_buy(proceeds)
        b["fills"].append({"date": day, "ticker": t, "side": "sell", "shares": p["shares"], "price": px, "fee": p["shares"] * px * SLIP,
                           "pnl": proceeds - p["cost"], "ret": proceeds / p["cost"] - 1, "reason": why, "entry_date": p["entry_date"],
                           "recorded_at": stamp})

    for order in b["pending"]:
        t, bar = order["ticker"], bars.get(order["ticker"])
        if pd.Timestamp(order["recorded_at"]) >= open_time:
            b["events"].append({"date": day, "ticker": t, "type": "late_order_rejected"})
            continue
        if order["side"] == "sell":
            if t not in b["positions"]:
                continue
            if good_bar(bar):
                sell(t, float(bar["open"]), "sma25_recovered")
            else:
                b["events"].append({"date": day, "ticker": t, "type": "sell_unfilled_carried"})
            continue
        if t in b["positions"] or len(b["positions"]) >= MAX_POS:
            continue
        if not good_bar(bar) or float(bar["high"]) <= float(bar["low"]):
            b["events"].append({"date": day, "ticker": t, "type": "unfilled_open"})
            continue
        fill = float(bar["open"]) * (1 + SLIP)
        budget = min(prev_eq * POS_PCT, float(order.get("turnover") or 0.0) * ADV_CAP, b["idle_units"] * io * (1 - ISLIP))
        sh = int(budget // fill)
        if sh < 1:
            b["events"].append({"date": day, "ticker": t, "type": "budget_below_one_share"})
            continue
        idle_sell(sh * fill)
        b["positions"][t] = {"shares": float(sh), "entry": fill, "cost": sh * fill, "entry_date": day, "age": 0, "mark": fill, "kind": "bnf"}
        b["fills"].append({"date": day, "ticker": t, "side": "buy", "shares": float(sh), "price": float(bar["open"]), "fee": sh * float(bar["open"]) * SLIP,
                           "pnl": None, "signal_date": order["signal_date"], "recorded_at": stamp})
    b["pending"] = []
    for t in list(b["positions"]):
        p = b["positions"][t]
        if p["entry_date"] != day:
            p["age"] += 1
        bar = bars.get(t)
        if good_bar(bar):
            p["mark"] = float(bar["close"])
            if p["age"] >= MAX_HOLD:
                sell(t, float(bar["close"]), "max_hold_close")
        elif p["age"] >= MAX_HOLD + 5:
            sell(t, p["mark"], "stale_price_max_hold")
    idle_val = b["idle_units"] * ic
    b["equity_value"] = idle_val + sum(p["shares"] * p["mark"] for p in b["positions"].values())
    b["idle_cash"] = idle_val
    b["cash"] = idle_val  # 画面の「現金」欄には1321で持っている空き資金を出す
    b["equity"].append({"date": day, "equity": b["equity_value"], "positions": len(b["positions"]), "base_close": ic, "recorded_at": stamp})
    b["last_session"] = day
    b["status"] = "observing"
    if plan is not None:
        orders = [{"ticker": t, "side": "sell", "shares": b["positions"][t]["shares"], "signal_date": day, "recorded_at": stamp}
                  for t in plan["exits"] if t in b["positions"]]
        free = MAX_POS - len(b["positions"]) + len(orders)
        buys = []
        if plan["breadth"] >= BREADTH and free > 0:
            for s in plan["signals"]:
                if s["ticker"] in b["positions"]:
                    continue
                est = int(min(b["equity_value"] * POS_PCT, s["turnover"] * ADV_CAP) // (s["close"] * (1 + SLIP)))
                buys.append({"ticker": s["ticker"], "side": "buy", "shares": est, "turnover": s["turnover"], "signal_date": day,
                             "recorded_at": stamp})
                if len(buys) >= free:
                    break
        b["pending"] = orders + buys
        b["decisions"].append({"date": day, "recorded_at": stamp, "members": plan["members"], "breadth": round(plan["breadth"], 4),
                               "signals": len(plan["signals"]), "top_signals": deepcopy(plan["signals"][:20]),
                               "orders": deepcopy(b["pending"])})
    return b
