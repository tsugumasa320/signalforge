"""フォワードテスト：TOPIX持ちっぱなし＋ストップ高翌日の当日決済の空売り（2026-12-05 登録）。

バックテスト（scripts/verify_short_overlay.py の S_STOPHIGH@U1000 / @U300）と同じルールを、登録日以降だけ毎日記録する。
過去にさかのぼった損益は作らない。

ルール（凍結）:
- 資産は全額 TOPIX ETF（1306）で持ち続ける（値動きだけを反映。信託報酬・分配金は無視）。
- その日の引けで「ストップ高引け」（終値＝高値 かつ 前日比+10%以上）になった銘柄を、
  売買代金上位N（前月末の20日平均売買代金。N=1000 または 300）から選ぶ。直近25日に±45%以上の段差がある銘柄は除く。
- 翌日の寄りで空売りし、同じ日の引けで買い戻す。1銘柄＝前日の資産の10%、最大5銘柄、1株単位、20日平均売買代金の多い順。
- コスト: 片道0.05%、貸株料1.15%/年（1日分）。プレミアム空売り料・売り禁などは記録用の欄（shortable / premium_fee）に
  手で書き込む前提で、損益には含めない。
- 値幅制限に張り付いて寄らなかった（高値＝安値）銘柄は約定なしとして記録する。
"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any

import pandas as pd

from signalforge.paper.forward_test import JST, fingerprint, good_bar

VERSION = 1
SLIP = 0.0005
BORROW = 0.0115
MAX_POS = 5
POS_PCT = 0.10
LIMIT_UP = 0.10
GLITCH = 0.45
TURNOVER_LOOKBACK = 20
INITIAL = 3_000_000.0

SPECS = {
    "topix_short_stophigh_u1000": {"label": "TOPIX＋ストップ高翌日の空売り（上位1000）", "top_n": 1000,
                                   "backtest_key": "S_STOPHIGH@U1000"},
    "topix_short_stophigh_u300": {"label": "TOPIX＋ストップ高翌日の空売り（上位300）", "top_n": 300,
                                  "backtest_key": "S_STOPHIGH@U300"},
}


def rules_for(key: str) -> dict[str, Any]:
    s = SPECS[key]
    return {"version": VERSION, "initial_cash": INITIAL, "base": "1306.T held 100% (price only)",
            "signal": "close >= high and close/prev_close-1 >= 0.10 (stop-high close), "
                      f"universe = top {s['top_n']} by 20-session avg turnover as of latest month-end; "
                      "skip names with a >=45% close-to-close move in the last 25 sessions",
            "trade": "short next open, cover same close; 10% of prior equity per name, max 5, 1-share lots, "
                     "priority = 20-session avg turnover",
            "slippage": SLIP, "borrow_annual": BORROW, "premium_fee": "recorded manually, not in PnL",
            "backtest": f"scripts/verify_short_overlay.py {s['backtest_key']}"}


def create_book(key: str, now: Any) -> dict[str, Any]:
    s = SPECS[key]
    return {"schema_version": VERSION, "strategy": key, "label": s["label"], "backtest_key": s["backtest_key"],
            "created_at": now.isoformat(), "start_date": now.astimezone(JST).date().isoformat(),
            "rules": rules_for(key), "rules_hash": fingerprint(rules_for(key)),
            "equity_value": INITIAL, "cash": INITIAL, "positions": {}, "last_base_close": None, "pending": [], "last_session": None,
            "decisions": [], "fills": [], "equity": [], "events": [], "issues": [], "status": "waiting_for_first_session"}


def _avg_turnover(f: pd.DataFrame, asof: pd.Timestamp) -> float | None:
    g = f.loc[:asof].tail(TURNOVER_LOOKBACK)
    if len(g) < TURNOVER_LOOKBACK or g.index[-1] != asof:
        return None
    tv = float((g["close"] * g["volume"]).mean())
    return tv if math.isfinite(tv) and tv > 0 else None


def top_universe(frames: dict[str, pd.DataFrame], universe: dict[str, Any], day: str, top_n: int) -> dict[str, float]:
    """前月末の20日平均売買代金で上位 top_n（銘柄→売買代金）。"""
    cal = frames["1321.T"].index
    cal = cal[cal <= pd.Timestamp(day)]
    if len(cal) < 2:
        return {}
    per = cal.to_period("M")
    ends = [cal[i] for i in range(len(cal) - 1) if per[i] != per[i + 1]]
    if not ends:
        return {}
    asof = ends[-1]
    scores = []
    for t in universe:
        f = frames.get(t)
        if f is None:
            continue
        tv = _avg_turnover(f, asof)
        if tv is not None:
            scores.append((tv, t))
    scores.sort(reverse=True)
    return {t: tv for tv, t in scores[:top_n]}


def candidates(frames: dict[str, pd.DataFrame], universe: dict[str, Any], day: str, top_n: int) -> list[dict[str, Any]]:
    """その日の引けでストップ高引けになった銘柄（翌日寄りの空売り候補）。"""
    out = []
    for t in top_universe(frames, universe, day, top_n):
        f = frames[t].loc[:day]
        if len(f) < 27 or str(f.index[-1].date()) != day:
            continue
        bar = f.iloc[-1].to_dict()
        if not good_bar(bar):
            continue
        c, prev = float(f["close"].iloc[-1]), float(f["close"].iloc[-2])
        if not (prev > 0 and c >= float(bar["high"]) and c / prev - 1 >= LIMIT_UP):
            continue
        moves = f["close"].tail(26).pct_change().abs().dropna().iloc[:-1]
        if len(moves) and float(moves.max()) >= GLITCH:
            continue
        tv = _avg_turnover(f, f.index[-1])
        out.append({"ticker": t, "close": c, "change": c / prev - 1, "turnover": tv or 0.0,
                    "shortable": None, "premium_fee": None})
    out.sort(key=lambda x: (-x["turnover"], x["ticker"]))
    return out


def advance(original: dict[str, Any], day: str, bars: dict[str, dict[str, float] | None], cands: list[dict[str, Any]],
            now: Any, *, plan: bool = True) -> dict[str, Any]:
    """1営業日ぶん進める。bars はその日の生の四本値（raw_bar の形）。"""
    if original["rules_hash"] != fingerprint(rules_for(original["strategy"])):
        raise ValueError("Forward rules changed; create a new cohort")
    if day <= original["start_date"] or (original["last_session"] and day <= original["last_session"]):
        return deepcopy(original)
    if pd.Timestamp(now) < pd.Timestamp(day + " 16:00", tz=JST):
        raise ValueError("Session has not closed")
    b = deepcopy(original)
    if b["issues"]:
        return b
    base = bars.get("1306.T")
    if not good_bar(base):
        b["issues"].append({"date": day, "ticker": "1306.T", "reason": "missing_base_bar"})
        b["status"] = "needs_review"
        return b
    prev_eq = b["equity_value"]
    close = float(base["close"])
    split = float(base.get("split") or 1) or 1.0
    if b["last_base_close"]:
        b["equity_value"] *= close * split / b["last_base_close"]
    b["last_base_close"] = close
    open_time = pd.Timestamp(day + " 09:00", tz=JST)
    for order in b["pending"]:
        t, bar = order["ticker"], bars.get(order["ticker"])
        if pd.Timestamp(order["recorded_at"]) >= open_time:
            b["events"].append({"date": day, "ticker": t, "type": "late_order_rejected"})
            continue
        if not good_bar(bar) or float(bar["high"]) <= float(bar["low"]):
            b["events"].append({"date": day, "ticker": t, "type": "unfilled_open"})
            continue
        ent = float(bar["open"]) * (1 - SLIP)
        sh = int(prev_eq * POS_PCT // ent)
        if sh < 1:
            continue
        ex = float(bar["close"]) * (1 + SLIP)
        fee = sh * ent * BORROW / 245
        pnl = sh * (ent - ex) - fee
        b["equity_value"] += pnl
        b["fills"].append({"date": day, "ticker": t, "side": "short_open_cover_close", "shares": sh, "entry": ent, "exit": ex,
                           "borrow_fee": fee, "pnl": pnl, "signal_date": order["signal_date"], "recorded_at": now.isoformat(),
                           "shortable": None, "premium_fee": None})
    b["pending"] = []
    b["equity"].append({"date": day, "equity": b["equity_value"], "base_close": close, "recorded_at": now.isoformat()})
    b["cash"] = b["equity_value"]  # 既存のフォワード画面との互換（現金＝評価額として表示）
    b["last_session"] = day
    b["status"] = "observing"
    if plan:
        stamp = now.isoformat()
        orders = [{"ticker": c["ticker"], "side": "short_next_open", "signal_date": day, "recorded_at": stamp}
                  for c in cands[:MAX_POS]]
        b["pending"] = orders
        b["decisions"].append({"date": day, "recorded_at": stamp, "candidates": deepcopy(cands), "orders": deepcopy(orders)})
    return b
