"""組み合わせ（マッシュアップ）とパラメータ調整の検証（事前登録 2026-12-05、結果を見る前に固定）。

土台は xsec_batch と同じ（PIT上位300・翌寄り約定・100株単位・300万円・手数料0円・片道0.05%）。
1321 は片道0.02%。期間 2015-07-09〜、前半〜2020-12-31／後半2021-01-01〜。

A. 組み合わせ（パラメータは既存のまま。調整なし）
- K1_bnf_sweep       : BNF型（乖離−20%・25日線回復で売り・最大10日・5銘柄）。使っていない現金は1321で持つ
                       （株の買付・売却のたびに1321を片道0.02%で売買したものとみなす）
- K2_bnf_1321_half   : BNF型（現金のまま）50%＋1321買い持ち50%、月末に比率を戻す（戻すときに動かした額へ0.02%）
- K3_bnf_low_half    : BNF型50%＋低位株50%、月末に戻す（0.05%）
- K4_bnf_low_1321    : BNF型・低位株・1321を3分の1ずつ、月末に戻す
- K5_bnfsweep_low    : K1（BNF型＋現金は1321）50%＋低位株50%、月末に戻す

B. パラメータ調整（現金は1321で持つ形で）。選び方は「前半（2015-07〜2020）のシャープレシオが最大のもの」1つ。
   後半（2021〜）はその選んだ1つの成績を、調整に使っていない期間の成績として報告する。
- BNF型 96通り: 乖離 {−15, −20, −25, −30%} × 最大保有 {5, 10, 20日} × 売りの基準線 {10日線, 25日線}
               × 銘柄数 {5, 10}（1銘柄の比率は 1/銘柄数）× 地合いフィルタ {なし, あり}
- 低位株 8通り : 株価の下限 {100, 200円} × 銘柄数 {5, 10} × 地合いフィルタ {なし, あり}
- 地合いフィルタ: ユニバース300銘柄のうち終値が200日線より上の銘柄が半分以上の日だけ新規に買う（当日終値で判定）。
  1321 の調整後データは2015-07からしかなく200日線が前半の初めに作れないため、銘柄の広がりで代用する。

合格基準（既存と同じ・すべて必要）: 全期間年率>1321、前後半とも>1321、スリッページ2倍でも年率>1321、
最大DD悪化5pt以内、（個別株を含むもの）実現益上位3銘柄を除いても年率>1321。
Bで選んだものはさらに「後半のシャープレシオがK1以上」を採用の条件にする（調整した分だけ後半で良くなっていること）。
本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import itertools
import math
from typing import Any

import numpy as np
import pandas as pd

from signalforge.research import index_anomalies as ia
from signalforge.research import xsec_batch as xb

SPLIT = pd.Timestamp("2021-01-01")
BENCH_SLIP = 0.0002
BNF_GRID = list(itertools.product((0.15, 0.20, 0.25, 0.30), (5, 10, 20), (10, 25), (5, 10), (False, True)))
LOW_GRID = list(itertools.product((100, 200), (5, 10), (False, True)))
BASE_BNF = (0.20, 10, 25, 5, False)


def bench_on(p: xb.Panel, b: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """1321 の日次リターン（cal 上、無い日は0）と地合いフラグ（200日線より上の銘柄が半分以上）。"""
    close = b["close"].reindex(p.cal)
    ret = close.pct_change().fillna(0.0).to_numpy()
    sma200 = pd.DataFrame(p.c).rolling(200, min_periods=150).mean().to_numpy()
    with np.errstate(invalid="ignore"):
        above = np.where(p.member & np.isfinite(sma200), p.c > sma200, np.nan)
    share = np.nanmean(above, axis=1)
    up = np.nan_to_num(share, nan=0.0) >= 0.5
    return ret, up


def bnf_score(p: xb.Panel, kairi: float, regime_up: np.ndarray | None) -> np.ndarray:
    sma = xb._rolling_mean(p.c, 25)
    k = p.c / sma - 1.0
    s = np.where(k <= -kairi, -k, np.nan)
    if regime_up is not None:
        s = np.where(regime_up[:, None], s, np.nan)
    return s


def low_score(p: xb.Panel, floor: float, regime_up: np.ndarray | None) -> np.ndarray:
    s = np.where(p.c >= floor, -p.c, np.nan)
    if regime_up is not None:
        s = np.where(regime_up[:, None], s, np.nan)
    return s


def run_bnf(p, start_i, params, *, slippage, sweep=None, exclude=None):
    kairi, hold, sma, npos, regime = params
    ret, up, _use = sweep
    sc = bnf_score(p, kairi, up if regime else None)
    return xb.simulate(p, sc, "bnf", start_i=start_i, slippage=slippage, hold_days=hold, exit_sma=sma,
                       max_pos=npos, pos_pct=1.0 / npos, sweep=ret if sweep[2] else None, exclude=exclude)


def run_low(p, start_i, params, *, slippage, sweep=None, exclude=None):
    floor, npos, regime = params
    ret, up, _use = sweep
    sc = low_score(p, floor, up if regime else None)
    return xb.simulate(p, sc, "monthly", start_i=start_i, slippage=slippage, max_pos=npos, pos_pct=1.0 / npos,
                       sweep=ret if sweep[2] else None, exclude=exclude)


def blend(curves: list[pd.Series], weights: list[float], *, cost: float, initial: float = xb.INITIAL_CASH) -> pd.Series:
    """各資産曲線を日次リターンで合成し、月末に目標比率へ戻す。戻すときに動かした額へ cost を払う。"""
    df = pd.concat(curves, axis=1).ffill().dropna()
    r = df.pct_change().fillna(0.0).to_numpy()
    w = np.array(weights, dtype=float)
    hold = initial * w
    out = np.empty(len(df))
    month = df.index.to_period("M")
    for i in range(len(df)):
        if i > 0:
            hold = hold * (1.0 + r[i])
        tot = hold.sum()
        if i + 1 < len(df) and month[i] != month[i + 1]:
            target = tot * w
            tot -= np.abs(target - hold).sum() * cost
            hold = tot * w
        out[i] = hold.sum()
    return pd.Series(out, index=df.index)


def evaluate(eq: pd.Series, trades: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    m = ia.metrics(eq, SPLIT)
    if trades is not None:
        m.update(ia.trade_stats([t["pnl"] for t in trades]))
    return m


def top3_tickers(trades: list[dict[str, Any]]) -> list[str]:
    by: dict[str, float] = {}
    for t in trades:
        by[t["ticker"]] = by.get(t["ticker"], 0.0) + t["pnl"]
    return [k for k, _ in sorted(by.items(), key=lambda kv: -kv[1])[:3]]


def gates(m: dict[str, Any], m2x: dict[str, Any], bm: dict[str, Any], ex_top3_cagr: float | None) -> dict[str, Any]:
    g = {
        "1_cagr_beats_1321": bool(m["cagr_pct"] > bm["cagr_pct"]),
        "2_both_halves_beat_1321": bool(m["first_half_cagr_pct"] > bm["first_half_cagr_pct"]
                                        and m["second_half_cagr_pct"] > bm["second_half_cagr_pct"]),
        "3_beats_at_2x_slippage": bool(m2x["cagr_pct"] > bm["cagr_pct"]),
        "4_max_dd_within_5pt": bool(m["max_dd_pct"] >= bm["max_dd_pct"] - 5.0),
    }
    if ex_top3_cagr is not None:
        g["5_ex_top3_beats_1321"] = bool(ex_top3_cagr > bm["cagr_pct"])
    return {"gates": g, "passed": bool(all(g.values()))}


def label_bnf(params) -> str:
    k, h, s, n, rg = params
    return f"乖離−{round(k * 100)}%・最大{h}日・{s}日線で売り・{n}銘柄・地合い{'あり' if rg else 'なし'}"


def label_low(params) -> str:
    f, n, rg = params
    return f"{f}円以上・{n}銘柄・地合い{'あり' if rg else 'なし'}"


def finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and math.isfinite(x)
