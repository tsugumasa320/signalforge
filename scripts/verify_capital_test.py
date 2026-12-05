"""資金ありの検証：資金を考えない検証で合格した戦略を、1321買い持ちと同じ物差し（300万円）で比べる（事前登録 2026-12-05）。

条件: 初期300万円・最大5銘柄・1銘柄20%・100株単位・手数料0円・片道0.05%（2倍0.10%）。期間 2016-12-01〜（直近10年）。
候補が多い日の優先順位（結果を見る前に固定）: BNF型＝乖離が深い順、DUKE型＝出来高倍率（当日÷50日平均）が大きい順、
強い引けの持ち越し＝当日の上昇率が大きい順。
対象: signal_test_verification.json で合格した全組み合わせ。
合格基準（これまでの資金ありの検証と同じ）: 全期間年率>1321、前後半とも>1321、コスト2倍でも年率>1321、
最大DD悪化5pt以内、実現益上位3銘柄を除いても年率>1321。

  uv run python scripts/verify_capital_test.py --part bnf   # BNF型（5対象）
  uv run python scripts/verify_capital_test.py --part rest  # DUKE型・強い引け
  uv run python scripts/verify_capital_test.py --merge
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "capital"
PUBLISHED = ROOT / "data" / "published" / "capital_test_verification.json"
S1, S2 = 0.0005, 0.0010
UNI_CODE = {v: k for k, v in vst.UNAMES.items()}


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


REFERENCE = ("BNF@U300", "LOW@U300")  # 合格していなくても参考として必ず回す（以前の主力候補）


def passed_keys() -> list[str]:
    sig = json.loads((ROOT / "data/published/signal_test_verification.json").read_text())
    keys = [k for k, g in sig["gates"].items() if g["passed"]]
    return keys + [k for k in REFERENCE if k not in keys]


def runner(strategy: str, m: st.Mats, mask: np.ndarray, liquid: np.ndarray):
    c = m.c
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy == "BNF":
            sma25 = st.roll(c, 25)
            ent = st.entries_for("BNF", m, mask, None, sma25)
            score = -(c / sma25 - 1)
            flag = st._b(c >= sma25)
            return lambda slip, ex=None: st.run_capital(m, ent, score, flag, 10, start_i=si_of(m), slippage=slip, exclude=ex)
        if strategy == "DUKE2":
            tr = st.Trend(m, liquid)
            ent = st.entries_for("DUKE2", m, mask, None, None, tr)
            score = m.v / st.shift(st.roll(m.v, 50), 1)
            return lambda slip, ex=None: st.run_capital(m, ent, score, tr.duke_exit, 250, start_i=si_of(m), slippage=slip, stop=0.10, exclude=ex)
        if strategy == "LOW":
            ent = st.entries_for("LOW", m, mask, None, None)
            return lambda slip, ex=None: st.run_capital(m, ent, -c, None, 21, start_i=si_of(m), slippage=slip, exclude=ex)
        if strategy == "COSTRONG":
            sig = st.co_mask(m, mask, st.CO_BASE)
            score = c / st.shift(c, 1) - 1
            return lambda slip, ex=None: st.run_capital_overnight(m, sig, score, start_i=si_of(m), slippage=slip, exclude=ex)
    raise ValueError(strategy)


def si_of(m: st.Mats) -> int:
    return int(np.searchsorted(m.cal.values, np.datetime64(st.START)))


def run_part(part: str) -> dict:
    keys = [k for k in passed_keys() if (k.startswith(("BNF@", "LOW@")) if part == "bnf" else not k.startswith(("BNF@", "LOW@")))]
    m = vst.load()
    masks = st.universe_masks(m)
    out = {}
    for key in keys:
        strategy, uni = key.split("@")
        run = runner(strategy, m, masks[uni], masks["Uliq"])
        eq, trades = run(S1)
        eq2, _ = run(S2)
        by: dict[int, float] = {}
        for t in trades:
            by[t["ticker_i"]] = by.get(t["ticker_i"], 0.0) + t["pnl"]
        top3 = {j for j, _ in sorted(by.items(), key=lambda kv: -kv[1])[:3]}
        eqx, _ = run(S1, top3)
        for t in trades:
            t["ticker"] = m.tickers[t.pop("ticker_i")]
        rep = iz.report(eq, trades, initial=st.CAPITAL, cal=m.cal)
        out[key] = {"metrics": ia.metrics(eq, st.SPLIT), "metrics_2x": ia.metrics(eq2, st.SPLIT),
                    "trade_stats": ia.trade_stats([t["pnl"] for t in trades]), "ex_top3_cagr_pct": round(float(ia._cagr(eqx)), 2),
                    "top3": [m.tickers[j] for j in top3], "summary": rep["summary"], "yearly": rep["yearly"],
                    "monthly_equity": rep["monthly_equity"]}
        log(f"{key}: CAGR {out[key]['metrics']['cagr_pct']} Sharpe {out[key]['metrics']['sharpe']}")
    return out


def merge() -> dict:
    b = ia.load_1321()
    bench = st.CAPITAL * b["close"] / b["close"].iloc[0]
    bm = ia.metrics(bench, st.SPLIT)
    tp = ia.load_topix()
    topix = st.CAPITAL * tp["close"] / tp["close"].iloc[0]
    tm = ia.metrics(topix, st.SPLIT)
    res = {}
    for f in sorted(OUT.glob("*.json")):
        res.update(json.loads(f.read_text()))
    sig = json.loads((ROOT / "data/published/signal_test_verification.json").read_text())
    names = {r["key"]: (r["name"], r["universe_name"], r["style"]) for r in sig["results"]}
    rows, gates = [], {}
    for key, r in res.items():
        m, m2 = r["metrics"], r["metrics_2x"]
        g = {
            "1_cagr_beats_1321": bool(m["cagr_pct"] > bm["cagr_pct"]),
            "2_both_halves_beat_1321": bool(m["first_half_cagr_pct"] > bm["first_half_cagr_pct"] and m["second_half_cagr_pct"] > bm["second_half_cagr_pct"]),
            "3_beats_at_2x_slippage": bool(m2["cagr_pct"] > bm["cagr_pct"]),
            "4_max_dd_within_5pt": bool(m["max_dd_pct"] >= bm["max_dd_pct"] - 5.0),
            "5_ex_top3_beats_1321": bool(r["ex_top3_cagr_pct"] > bm["cagr_pct"]),
        }
        gates[key] = {"gates": g, "passed": bool(all(g.values()))}
        n, u, s = names.get(key, (key, "", ""))
        rows.append({"key": key, "reference": key in REFERENCE and not sig["gates"].get(key, {}).get("passed"), "name": n, "universe_name": u, "style": s, **m, **r["trade_stats"],
                     "cagr_2x_pct": m2["cagr_pct"], "ex_top3_cagr_pct": r["ex_top3_cagr_pct"], "final": r["summary"]["final"]})
    curves = {k: r["monthly_equity"] for k, r in res.items()}
    curves["1321_buy_hold"] = iz.monthly_equity(bench)
    curves["topix_buy_hold"] = iz.monthly_equity(topix)
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "benchmark": {"strategy": "1321_buy_hold", **bm, "final": round(float(bench.iloc[-1]), 0)},
            "topix": {"strategy": "topix_buy_hold", **tm, "final": round(float(topix.iloc[-1]), 0)},
            "results": rows, "gates": gates, "monthly_equity": curves,
            "yearly": {k: r["yearly"] for k, r in res.items()}, "doc": __doc__,
            "disclaimer": "本検証は研究目的で、投資助言ではありません。"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices=("bnf", "rest"))
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.part:
        (OUT / f"{a.part}.json").write_text(json.dumps(run_part(a.part), default=ia._json_default))
    if a.merge:
        PUBLISHED.write_text(json.dumps(merge(), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
        log("merged")


if __name__ == "__main__":
    main()
