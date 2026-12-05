"""資金を考えないシグナル検証（signalforge.research.signal_test の事前登録どおり）。

  uv run python scripts/verify_signal_test.py --universe U300   # 対象銘柄ごとに実行（U300 U1000 Umid Uliq Uall）
  uv run python scripts/verify_signal_test.py --merge
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st
from signalforge.research import xsec_batch as xb

OUT = ROOT / "out" / "signal"
PUBLISHED = ROOT / "data" / "published" / "signal_test_verification.json"
SLIPS = (0.0005, 0.0010, 0.0030)
NAMES = {
    "BNF": "BNF型（乖離−20%・25日線回復で売り）",
    "LOW": "低位株（月末に安い5銘柄・21日）⚠分割調整後の株価で選ぶため有利に偏る",
    "VOTE3": "多数決 8つ中3つ以上で買い",
    "VOTE4": "多数決 8つ中4つ以上で買い",
    "VOTE5": "多数決 8つ中5つ以上で買い",
    "DUKE1": "DUKE型 昨年来高値更新",
    "DUKE2": "DUKE型 3年来高値更新",
    "DUKE3": "DUKE型 昨年来高値＋出来高1.5倍＋地合い良好",
    "TVOTE4": "順張り多数決 8つ中4つ以上",
    "TVOTE5": "順張り多数決 8つ中5つ以上",
    "TVOTE6": "順張り多数決 8つ中6つ以上",
    "RSI2": "RSI(2)10以下・200日線より上",
    "PULL3": "3日続落・200日線より上",
    "DROP7": "1日−7%以上の急落",
    "BBREV": "ボリンジャー−2σ割れ",
    "GC": "ゴールデンクロス（25日×75日）",
    "DON20": "20日高値ブレイク（タートル）",
    "DON55": "55日高値ブレイク",
    "MACD": "MACDゴールデンクロス・200日線より上",
    "NR7": "NR7（値幅縮小）",
    "VOLBRK": "出来高3倍の大陽線",
    "MOM": "12−1か月モメンタム上位10",
    "OCGAP3": "3%以上安く寄ったら寄り買い→引け売り",
    "OCGAP5": "5%以上安く寄ったら寄り買い→引け売り",
    "COSTRONG": "強い引け（+3%・高値引け・出来高2倍）→翌寄り売り",
    "COWEAK": "弱い引け（−5%・安値引け）→翌寄り売り",
    "SIMPLEREV": "イザナミ「シンプル逆張り」（指値・翌々寄り売り）",
    "EXRIGHTS": "権利付き最終日の4日前に買い（3・9月）",
    "LOWVOL": "低ボラ株10銘柄（月次）",
    "MREV": "月単位の逆張り（直近1か月の下落上位10）",
    "PRICE52": "52週高値に近い10銘柄（月次）",
    "HIGHVOL": "出来高が50日で最大の日に買い（20日）",
    "S_STOPHIGH": "【売り】ストップ高の翌日を日中だけ売り",
    "S_TOPGAIN": "【売り】前日の上昇率上位5を日中だけ売り",
    "S_YORIZOKO": "【売り】寄り底の大陽線の翌日を日中だけ売り",
    "S_OVERBOUGHT": "【売り】25日線+20%以上を売り（BNF型の逆）",
    "S_BREAKDOWN": "【売り】20日安値割れを売り",
}
UNAMES = {"U300": "売買代金上位300", "U1000": "上位1000", "Umid": "上位301〜1000（中小型）",
          "Uliq": "売買代金1億円以上", "Uall": "1000万円以上（ほぼ全銘柄）", "Usmall": "1001位以下・1000万円以上（小型株）"}


def log(m: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {m}", flush=True)


def load() -> st.Mats:
    from signalforge.research import bnf_kairi_flat as base

    raw = base.load_all_ohlcv()
    stocks = xb.common_stock_tickers(ROOT / "config/forward/universe.json")
    frames = {}
    for t in list(raw):
        f = raw.pop(t)
        if stocks is None or t in stocks:
            f = base.add_features(f)[["open", "high", "low", "close", "volume", "turnover_20"]]
            f = f[f.index >= pd.Timestamp("2012-06-01")]
            if len(f) > 30:
                frames[t] = f
    cal = pd.DatetimeIndex(sorted(set().union(*[f.index for f in frames.values()])))
    m = st.Mats(frames, cal)
    frames.clear()
    return m


def run_universe(m: st.Mats, uni: str, group: str) -> dict:
    masks = st.universe_masks(m)
    mask = masks[uni]
    liquid = masks["Uliq"]
    masks_all = {"Uall": masks["Uall"]}
    del masks
    if group == "a":
        bv, sv, sma25 = st.sub_signals(m)
        tr = st.Trend(m, liquid)
    else:
        bv = sv = sma25 = tr = None
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    months = m.cal[si:].strftime("%Y-%m")

    def monthly_cum(daily: np.ndarray) -> list[float]:
        cum = pd.Series(np.cumsum(daily[si:]) * st.NOTIONAL / 1e4, index=months)
        return [round(float(v), 1) for v in cum.groupby(level=0).last().to_numpy()]

    month_keys = sorted(set(months))
    out = {}
    base = masks_all["Uall"] if group in ("d",) else None
    for strat in st.GROUPS[group]:
        if strat in st.SHORTS and uni not in st.SHORT_UNIVERSES:
            continue
        if strat in st.NEW_LONG + st.SHORTS:
            ent = "new"
        elif strat in st.OPEN_CLOSE:
            ent = None
        elif strat in st.CLASSIC_REV + st.CLASSIC_TREND:
            ent, xf, hold, stop = st.classic(strat, m, mask)
        else:
            ent = st.entries_for(strat, m, mask, bv, sma25, tr)
            xf, hold, stop = st.exits_for(strat, m, sv, sma25, tr)
        res = {}
        for slip in SLIPS:
            if isinstance(ent, str):
                trades, sret, cnt = st.new_rule(strat, m, mask, base, start_i=si, slippage=slip)
            elif ent is None:
                trades, sret, cnt = st.run_open_close(strat, m, mask, start_i=si, slippage=slip)
            else:
                trades, sret, cnt = st.run_signals(m, ent, xf, hold, start_i=si, slippage=slip, stop=stop)
            dn = st.attach_bench(trades, *bn, "bret_n", daily=slip == SLIPS[0])
            dt = st.attach_bench(trades, *bt, "bret_t", daily=slip == SLIPS[0])
            if slip == SLIPS[2]:
                res[str(slip)] = {"halves": st.half_stats(trades, m.cal)}
                continue
            curve, need = st.pnl_curve(m, sret, cnt, si)
            r = {"halves": st.half_stats(trades, m.cal), "curve": ia.metrics(curve, st.SPLIT), "required_capital": need,
                 "total_pnl": round(float(curve.iloc[-1] - need), 0),
                 "avg_open_positions": round(float(cnt[si:].mean()), 1), "max_open_positions": int(cnt[si:].max())}
            if slip == SLIPS[0]:
                r["cum"] = {"m": month_keys, "s": monthly_cum(sret), "n": monthly_cum(dn), "t": monthly_cum(dt)}
                for t in trades:
                    t["ticker"] = m.tickers[t.pop("ticker_i")]
                rep = iz.report(curve, trades, initial=need, cal=m.cal)
                r["summary"] = rep["summary"]
                r["yearly"] = rep["yearly"]
                r["monthly_equity"] = rep["monthly_equity"]
                r["return_distribution"] = rep["return_distribution"]
                r["by_holding"] = rep["by_holding"]
            res[str(slip)] = r
        out[strat] = res
        log(f"{uni} {strat}: trades={res[str(SLIPS[0])]['halves']['all'].get('trades')}")
    return out


def merge() -> dict:
    b = ia.load_1321()
    bench = 3_000_000.0 * b["close"] / b["close"].iloc[0]
    bm = ia.metrics(bench, st.SPLIT)
    tp = ia.load_topix()
    topix = 3_000_000.0 * tp["close"] / tp["close"].iloc[0]
    rows, gates, cums = [], {}, {}
    curves = {"1321_buy_hold": iz.monthly_equity(bench), "topix_buy_hold": iz.monthly_equity(topix)}
    for uni in st.UNIVERSES:
        d = {}
        for g in st.GROUPS:
            f = OUT / f"{uni}_{g}.json"
            if f.exists():
                d.update(json.loads(f.read_text()))
        for strat, res in d.items():
            r1, r2 = res[str(SLIPS[0])], res[str(SLIPS[1])]
            key = f"{strat}@{uni}"
            h = r1["halves"]
            row = {"key": key, "strategy": strat, "style": st.STYLE[strat], "universe": uni, "name": NAMES[strat], "universe_name": UNAMES[uni],
                   **{f"{k}": h["all"].get(k) for k in ("trades", "win_rate", "avg_win_pct", "avg_loss_pct", "expectancy_pct", "profit_factor")},
                   "h1_expectancy_pct": h["h1"].get("expectancy_pct"), "h2_expectancy_pct": h["h2"].get("expectancy_pct"),
                   "h1_profit_factor": h["h1"].get("profit_factor"), "h2_profit_factor": h["h2"].get("profit_factor"),
                   "expectancy_2x_pct": r2["halves"]["all"].get("expectancy_pct"),
                   **{f"{p}_{k}": h[p].get(f"{k}_pct") for p in ("all", "h1", "h2") for k in ("excess_nikkei", "excess_topix")},
                   "excess_nikkei_win_rate": h["all"].get("excess_nikkei_win_rate"),
                   **{f"x2_{p}_{k}": r2["halves"][p].get(f"{k}_pct") for p in ("h1", "h2") for k in ("excess_nikkei", "excess_topix")},
                   "expectancy_slip030_pct": res[str(SLIPS[2])]["halves"]["all"].get("expectancy_pct"),
                   "h1_expectancy_slip030_pct": res[str(SLIPS[2])]["halves"]["h1"].get("expectancy_pct"),
                   "h2_expectancy_slip030_pct": res[str(SLIPS[2])]["halves"]["h2"].get("expectancy_pct"),
                   "avg_hold_days": r1["summary"].get("avg_hold_days"),
                   "avg_open_positions": r1["avg_open_positions"], "max_open_positions": r1["max_open_positions"],
                   "required_capital": r1["required_capital"], "total_pnl": r1["total_pnl"],
                   **{f"curve_{k}": v for k, v in r1["curve"].items()}}
            rows.append(row)
            g2 = r2["halves"]
            pos2 = lambda p, k, g2=g2: (g2[p].get(k) or -1) > 0
            # 2026-12-05 基準変更（ユーザーと合意）：Sharpe の比較をやめ、同じ日に同額で指数を持った場合との差（超過期待値）で判定
            if strat in st.SHORTS:  # 売り：指数との比較はしない（貸株料込みの期待値だけ）
                for k in list(row):
                    if "excess" in k:
                        row[k] = None
                g = {"1_expectancy_positive_both_halves_at_2x": bool(pos2("h1", "expectancy_pct") and pos2("h2", "expectancy_pct"))}
                gates[key] = {"gates": g, "passed": bool(all(g.values()))}
                curves[key] = r1["monthly_equity"]
                cums[key] = r1.get("cum")
                continue
            g = {
                "1_expectancy_positive_both_halves_at_2x": bool(pos2("h1", "expectancy_pct") and pos2("h2", "expectancy_pct")),
                "2_beats_nikkei_both_halves_at_2x": bool(pos2("h1", "excess_nikkei_pct") and pos2("h2", "excess_nikkei_pct")),
                "3_beats_topix_both_halves_at_2x": bool(pos2("h1", "excess_topix_pct") and pos2("h2", "excess_topix_pct")),
            }
            gates[key] = {"gates": g, "passed": bool(all(g.values()))}
            curves[key] = r1["monthly_equity"]
            cums[key] = r1.get("cum")
    return {
        "schema_version": 1,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "benchmark": {"strategy": "1321_buy_hold", **bm},
        "topix": {"strategy": "topix_buy_hold", **ia.metrics(topix, st.SPLIT)},
        "results": rows,
        "gates": gates,
        "monthly_equity": curves,
        "cum_vs_index": cums,
        "names": NAMES,
        "universe_names": UNAMES,
        "method": {"doc": st.__doc__, "slippage": list(SLIPS)},
        "disclaimer": "本検証は研究目的で、投資助言ではありません。",
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--group", default="a", help="カンマ区切りで複数可: " + ",".join(st.GROUPS))
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.universe:
        m = load()
        log(f"loaded {len(m.tickers)} tickers x {len(m.cal)} days")
        for g in a.group.split(","):
            (OUT / f"{a.universe}_{g}.json").write_text(json.dumps(run_universe(m, a.universe, g), default=ia._json_default))
    if a.merge:
        PUBLISHED.write_text(json.dumps(merge(), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
        log("merged")


if __name__ == "__main__":
    main()
