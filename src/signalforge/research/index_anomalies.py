"""日経225 ETF（1321）の時間帯・季節性・ボラ管理アノマリー検証（事前登録）。

根拠（2026-12-05 調査）
- 日本株の上昇は夜間（引け→寄り）に偏る: "Stock prices in Japan rise at night" (J. Japanese & Int'l Economies, 2003)、
  ニッセイ基礎研「日米株式の写真相場から考える曜日効果・月替り効果」(2013)
- 前日に米国株が上がると日本の株価指数先物の翌日日中リターンは負になりやすい（逆張り）:
  Iwanaga, Journal of Investment Strategies 12(2), 2023
- 月替り効果（月末〜月初）: Ziemba, Japanese security market regularities; 積立NISA等の月初買付
- ボラティリティ管理: Moreira & Muir (2017) "Volatility-Managed Portfolios"

事前登録（結果を見る前に固定）
------------------------------
データ: ローカルキャッシュの 1321.T 調整後四本値（2015-07-09〜。それ以前は非正の値を含むため不使用）
約定: 寄り付き・引けのオークションで売買する想定。手数料0円＋片道スリッページ（基準0.02%、感応度0.04%/0.08%）
バリアント:
- V1_buy_hold      : 買い持ち（基準）
- V2_overnight     : 毎日 引けで買い→翌寄りで売り（夜間だけ保有）
- V3_gap_fade      : 買い持ち。ただし寄りの上窓（寄り/前日終値−1）が+1.0%以上の日は寄りで売り、引けで買い戻す
- V4_turn_of_month : 月末2営業日前の引け〜翌月3営業日目の引けだけ保有（それ以外は現金）
- V5_vol_managed   : 投資比率 = min(1.5, 15% / 過去20日実現ボラ)、引けで判定・引けで調整（差0.1未満は据え置き）、
                     1倍超の部分に信用金利年3%
合格基準（「儲けを増やす」案として採用する条件。すべて必要）:
1. 全期間の年率が V1 を上回る
2. 前半（〜2020-12-31）と後半（2021-01-01〜）の両方で年率が V1 を上回る
3. スリッページ2倍（片道0.04%）でも 1 を満たす
4. 最大DD が V1 より 5ポイント以上悪化しない
参考指標: Sharpe（リスク低減としての価値は別に記録するが、採用判定には使わない）

注意: V3 は寄りの上窓を寄り付き直前の気配・先物で判断する想定で、日足の始値を判定に使う（気配と始値の差は未再現）。
1321は端数口数で計算。税金は除く。本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from signalforge.data.cache import ParquetCache

START = "2016-12-01"  # 2026-12-05 直近10年に変更（以前は 2015-07-09〜）
SPLIT = "2021-01-01"
SLIPPAGE_GRID = (0.0002, 0.0004, 0.0008)
GAP_THRESHOLD = 0.01
VOL_TARGET = 0.15
VOL_WINDOW = 20
MAX_LEVERAGE = 1.5
REBAL_BAND = 0.1
MARGIN_RATE = 0.03
TOM_BEFORE = 2  # hold from the close of the 2nd-to-last session of a month
TOM_AFTER = 3  # ... through the close of the 3rd session of the next month
VARIANTS = ("V1_buy_hold", "V2_overnight", "V3_gap_fade", "V4_turn_of_month", "V5_vol_managed")


@dataclass
class Exposure:
    """Position held overnight into day t (e_on) and during day t's session (e_id)."""

    e_on: np.ndarray
    e_id: np.ndarray


def load_topix(start: str = START) -> pd.DataFrame:
    """TOPIX 連動ETF（1306.T）の調整後四本値。比較用（2026-12-05 追加）。"""
    df = ParquetCache().load("1306.T", "1d")
    if df is None or df.empty:
        raise SystemExit("1306.T not in cache")
    df = df.copy()
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_convert("UTC").tz_localize(None) if idx.tz is not None else idx
    df = df[["open", "high", "low", "close"]].astype(float).sort_index()
    df = df.loc[df.index >= pd.Timestamp(start)]
    df = df[(df > 0).all(axis=1)]
    # キャッシュに分割の未調整とみられる1日±25%超の段差がある（TOPIX ETF では起こりえない）。その日の変化を0として
    # 終値をつなぎ直す（始値・高値・安値も同じ比率で直す）。
    r = df["close"].pct_change().fillna(0.0)
    bad = r.abs() > 0.25
    if bad.any():
        factor = (1.0 + r.where(~bad, 0.0)).cumprod() / (1.0 + r).cumprod()
        df = df.mul(factor, axis=0)
    return df


def load_1321(start: str = START) -> pd.DataFrame:
    df = ParquetCache().load("1321.T", "1d")
    if df is None or df.empty:
        raise SystemExit("1321.T not in cache")
    df = df.copy()
    idx = pd.DatetimeIndex(df.index)
    df.index = idx.tz_convert("UTC").tz_localize(None) if idx.tz is not None else idx
    df = df[["open", "high", "low", "close"]].astype(float).sort_index()
    df = df.loc[df.index >= pd.Timestamp(start)]
    if (df <= 0).any().any():
        raise SystemExit("1321.T cache has non-positive bars after start")
    return df


def exposures(df: pd.DataFrame, variant: str) -> Exposure:
    n = len(df)
    ones = np.ones(n)
    if variant == "V1_buy_hold":
        return Exposure(ones.copy(), ones.copy())
    if variant == "V2_overnight":
        return Exposure(ones.copy(), np.zeros(n))
    if variant == "V3_gap_fade":
        gap = (df["open"] / df["close"].shift(1) - 1.0).to_numpy()
        e_id = np.where(np.nan_to_num(gap, nan=0.0) >= GAP_THRESHOLD, 0.0, 1.0)
        return Exposure(ones.copy(), e_id)
    if variant == "V4_turn_of_month":
        months = df.index.to_period("M")
        pos_in_month = pd.Series(np.arange(n), index=df.index).groupby(months).cumcount().to_numpy()
        size = pd.Series(1, index=df.index).groupby(months).transform("size").to_numpy()
        from_end = size - pos_in_month  # 1 = last session
        # Held after the close of day t: 2nd-to-last & last session, and sessions 1..(TOM_AFTER-1).
        hold_after_close = (from_end <= TOM_BEFORE) | (pos_in_month < TOM_AFTER - 1)
        held = np.r_[0.0, hold_after_close[:-1].astype(float)]  # position during (C_{t-1}, C_t]
        return Exposure(held.copy(), held.copy())
    if variant == "V5_vol_managed":
        rets = df["close"].pct_change()
        vol = rets.rolling(VOL_WINDOW).std() * math.sqrt(252)
        target = np.clip(VOL_TARGET / vol.to_numpy(), 0.0, MAX_LEVERAGE)
        w_after_close = np.zeros(n)
        cur = 0.0
        for i in range(n):
            t = target[i]
            if math.isfinite(t) and (abs(t - cur) >= REBAL_BAND or cur == 0.0):
                cur = float(t)
            w_after_close[i] = cur
        held = np.r_[0.0, w_after_close[:-1]]
        return Exposure(held.copy(), held.copy())
    raise ValueError(variant)


def simulate(df: pd.DataFrame, exp: Exposure, *, slippage: float, initial: float = 3_000_000.0) -> pd.Series:
    """Daily equity. Trades happen at the open (to e_id) and at the close (to next e_on)."""
    o = df["open"].to_numpy()
    c = df["close"].to_numpy()
    n = len(df)
    eq = np.empty(n)
    value = initial
    for i in range(n):
        if i > 0:
            # overnight leg: hold e_on[i] from previous close to today's open
            value *= 1.0 + exp.e_on[i] * (o[i] / c[i - 1] - 1.0)
            value -= value * max(exp.e_on[i] - 1.0, 0.0) * MARGIN_RATE / 252 * 0.5
        # open auction: move to e_id
        value -= value * abs(exp.e_id[i] - (exp.e_on[i] if i > 0 else 0.0)) * slippage
        value *= 1.0 + exp.e_id[i] * (c[i] / o[i] - 1.0)
        value -= value * max(exp.e_id[i] - 1.0, 0.0) * MARGIN_RATE / 252 * 0.5
        # close auction: move to tomorrow's overnight exposure
        nxt = exp.e_on[i + 1] if i + 1 < n else exp.e_id[i]
        value -= value * abs(nxt - exp.e_id[i]) * slippage
        eq[i] = value
    return pd.Series(eq, index=df.index)


def _cagr(eq: pd.Series) -> float:
    if len(eq) < 2:
        return 0.0
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    ratio = eq.iloc[-1] / eq.iloc[0]
    if ratio <= 0:
        return -100.0
    return (ratio ** (1 / years) - 1) * 100 if years > 0 else 0.0


def _sharpe(eq: pd.Series) -> float:
    r = eq.pct_change().dropna()
    return float(r.mean() / r.std() * math.sqrt(252)) if len(r) > 20 and r.std() > 0 else 0.0


def _max_dd(eq: pd.Series) -> float:
    return float((eq / eq.cummax() - 1).min() * 100)


def _turnover(exp: Exposure) -> float:
    """Average one-way traded exposure per year."""
    n = len(exp.e_on)
    moves = np.abs(exp.e_id - exp.e_on).sum() + np.abs(np.r_[exp.e_on[1:], exp.e_id[-1]] - exp.e_id).sum()
    return float(moves / max(n / 252, 1e-9))


def profit_factor_daily(eq: pd.Series) -> float | None:
    """Sum of positive daily P&L / sum of negative daily P&L (equity changes)."""
    d = eq.diff().dropna()
    loss = float(-d[d < 0].sum())
    return round(float(d[d > 0].sum()) / loss, 3) if loss > 0 else None


def trade_stats(pnls: list[float]) -> dict[str, float | int | None]:
    """Closed-trade profit factor, win rate and average win / average loss."""
    a = np.asarray(pnls, dtype=float)
    wins, losses = a[a > 0], a[a < 0]
    gl = float(-losses.sum())
    return {
        "profit_factor": round(float(wins.sum()) / gl, 3) if gl > 0 else None,
        "trades": len(a),
        "win_rate": round(float((a > 0).mean()), 3) if len(a) else None,
        "avg_win_loss_ratio": round(float(wins.mean() / -losses.mean()), 3) if len(wins) and len(losses) else None,
    }


def metrics(eq: pd.Series, split: pd.Timestamp) -> dict[str, float]:
    """Always includes Sharpe and the daily profit factor (project standard)."""
    first = eq[eq.index < split]
    second = eq[eq.index >= split]
    return {
        "cagr_pct": round(float(_cagr(eq)), 2),
        "total_return_pct": round((eq.iloc[-1] / eq.iloc[0] - 1) * 100, 2),
        "sharpe": round(_sharpe(eq), 3),
        "max_dd_pct": round(_max_dd(eq), 2),
        "first_half_cagr_pct": round(_cagr(first), 2),
        "second_half_cagr_pct": round(_cagr(second), 2),
        "first_half_sharpe": round(_sharpe(first), 3),
        "second_half_sharpe": round(_sharpe(second), 3),
        "profit_factor_daily": profit_factor_daily(eq),
    }


def run(df: pd.DataFrame, *, split: str = SPLIT) -> dict[str, Any]:
    sp = pd.Timestamp(split)
    results: list[dict[str, Any]] = []
    by_key: dict[tuple[str, float], dict[str, Any]] = {}
    curves: dict[str, list[dict[str, Any]]] = {}
    for v in VARIANTS:
        exp = exposures(df, v)
        for slip in SLIPPAGE_GRID:
            eq = simulate(df, exp, slippage=slip)
            m = {
                "strategy": v,
                "slippage_one_way_pct": round(slip * 100, 3),
                **metrics(eq, sp),
                "avg_exposure": round(float(np.mean((exp.e_on + exp.e_id) / 2)), 3),
                "turnover_per_year_x": round(_turnover(exp), 1),
            }
            results.append(m)
            by_key[(v, slip)] = m
            if slip == SLIPPAGE_GRID[0]:
                mm = eq.resample("ME").last().dropna()
                curves[v] = [{"date": str(i.date()), "equity": round(float(x), 0)} for i, x in mm.items()]

    base = by_key[("V1_buy_hold", SLIPPAGE_GRID[0])]
    gates: dict[str, Any] = {}
    for v in VARIANTS[1:]:
        r = by_key[(v, SLIPPAGE_GRID[0])]
        r2 = by_key[(v, SLIPPAGE_GRID[1])]
        g = {
            "1_cagr_beats_buy_hold": bool(r["cagr_pct"] > base["cagr_pct"]),
            "2_both_halves_beat_buy_hold": bool(
                r["first_half_cagr_pct"] > base["first_half_cagr_pct"]
                and r["second_half_cagr_pct"] > base["second_half_cagr_pct"]
            ),
            "3_beats_at_2x_slippage": bool(r2["cagr_pct"] > base["cagr_pct"]),
            "4_max_dd_within_5pt": bool(r["max_dd_pct"] >= base["max_dd_pct"] - 5.0),
        }
        gates[v] = {
            "gates": g,
            "passed": bool(all(g.values())),
            "risk_reduction_sharpe_both_halves": bool(
                r["first_half_sharpe"] > base["first_half_sharpe"]
                and r["second_half_sharpe"] > base["second_half_sharpe"]
            ),
        }
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(),
        "method": {
            "period": f"{df.index[0].date()}〜{df.index[-1].date()}",
            "split": split,
            "instrument": "1321.T ローカルキャッシュ調整後四本値（分配金調整込み）・端数口数",
            "costs": f"手数料0円＋片道スリッページ {', '.join(f'{s*100:.2f}%' for s in SLIPPAGE_GRID)}（寄り・引けオークション想定）",
            "variants": {
                "V1_buy_hold": "買い持ち（基準）",
                "V2_overnight": "引けで買い→翌寄りで売り（夜間のみ保有）",
                "V3_gap_fade": f"買い持ち＋寄りの上窓{GAP_THRESHOLD*100:.1f}%以上の日は寄りで売り引けで買い戻し",
                "V4_turn_of_month": f"月末{TOM_BEFORE}営業日前の引け〜翌月{TOM_AFTER}営業日目の引けだけ保有",
                "V5_vol_managed": (
                    f"投資比率=min({MAX_LEVERAGE}, {int(VOL_TARGET*100)}%/過去{VOL_WINDOW}日ボラ)・"
                    f"差{REBAL_BAND}未満は据え置き・信用金利年{int(MARGIN_RATE*100)}%"
                ),
            },
            "pre_registered_gates": [
                "1 全期間年率 > 買い持ち",
                f"2 前半（〜{split}）・後半の両方で年率 > 買い持ち",
                "3 スリッページ2倍でも 1",
                "4 最大DDの悪化が5ポイント以内",
            ],
            "not_replicated": [
                "V3の寄り前気配と始値の差",
                "寄り・引けオークションの実際の約定価格と市場インパクト",
                "税金（約20%）。V2〜V5は短期売買で課税が毎年発生（買い持ちは繰延）",
            ],
        },
        "results": results,
        "gates": gates,
        "equity_monthly": curves,
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def _json_default(o: Any) -> Any:
    if hasattr(o, "item"):
        return o.item()
    raise TypeError(type(o).__name__)


def main() -> None:
    ap = argparse.ArgumentParser(description="1321 time-of-day / seasonality / vol-managed anomaly test")
    ap.add_argument("--start", default=START)
    ap.add_argument("--split", default=SPLIT)
    ap.add_argument("--output", type=Path, default=Path("data/published/index_anomalies_verification.json"))
    args = ap.parse_args()
    df = load_1321(args.start)
    doc = run(df, split=args.split)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(doc, ensure_ascii=False, indent=2, default=_json_default) + "\n", encoding="utf-8")
    for r in doc["results"]:
        print(
            f"{r['strategy']:<17} slip {r['slippage_one_way_pct']:.2f}%  CAGR {r['cagr_pct']:+6.2f}%  "
            f"H1 {r['first_half_cagr_pct']:+6.2f}%  H2 {r['second_half_cagr_pct']:+6.2f}%  "
            f"Sharpe {r['sharpe']:.2f}  PF(日次) {r.get('profit_factor_daily')}  DD {r['max_dd_pct']:.1f}%  exp {r['avg_exposure']:.2f}  "
            f"turn {r['turnover_per_year_x']:.0f}x"
        )
    print(json.dumps(doc["gates"], ensure_ascii=False, indent=1))
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
