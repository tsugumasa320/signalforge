"""BNF型の作り直し（2026-12-05）：本人の手法に近づけた BNF2 と、条件をずらした版・資金ありの比較。

調査で分かった本人との違い（docs/strategy_counterparties.md、調査レポート）を直す:
  出口：25日線の回復まで待たず 1〜3日で売る ／ 入口：当日さらに売られたところを指値で買う（同値未約定）
  閾値：地合い（日経が200日線より下）なら深くする ／ 暴落時の「同じ日にまとめ買い」を抑える（1日の新規は3銘柄まで）
事前登録の基本形 BNF2_BASE＝乖離15%・指値−2%・2日・地合いで調整（signal_test.BNF2_BASE）。
候補が多い日の優先順位は、売買代金の多い順（plain）と乖離の深い順（deep）の両方を見る。
条件ずらし（4×3×3×2＝72通り）は「基本形の周りでも成績が崩れないか」を見るためのもので、一番良いものを選ぶためではない。

  uv run python scripts/verify_bnf2.py --universe U300   （U1000 も）
  uv run python scripts/verify_bnf2.py --merge
"""
from __future__ import annotations

import argparse
import itertools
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

OUT = ROOT / "out" / "bnf2"
PUBLISHED = ROOT / "data" / "published" / "bnf2_verification.json"
GRID = list(itertools.product((0.10, 0.15, 0.20, 0.25), (0.0, 0.02, 0.04), (1, 2, 3), (False, True)))


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def stats(trades, sret, cnt, m, si):
    h = st.half_stats(trades, m.cal)
    curve, _ = st.pnl_curve(m, sret, cnt, si)
    cm = ia.metrics(curve, st.SPLIT)
    return {k: h["all"].get(k) for k in ("trades", "win_rate", "expectancy_pct", "profit_factor", "excess_topix_pct", "excess_nikkei_pct")} | {
        "h1": h["h1"].get("expectancy_pct"), "h2": h["h2"].get("expectancy_pct"), "sharpe": cm.get("sharpe")}


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    # 同時シグナル数（対象銘柄に占める割合）で BNF2 の取引を分ける
    sig, lim, hd = st.bnf2(m, mask, *st.BNF2_BASE)
    share = sig.sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    tr, _, _ = st.run_signals(m, sig, None, hd, start_i=si, slippage=0.0005, limit=lim)
    breadth = []
    for lo, hi in ((0, 0.01), (0.01, 0.03), (0.03, 0.10), (0.10, 1.01)):
        r = np.array([t["ret"] for t in tr if lo <= share[t["entry_i"] - 1] < hi])
        if len(r):
            breadth.append({"lo": lo, "hi": hi, "trades": len(r), "days": len({t["entry_i"] for t in tr if lo <= share[t["entry_i"] - 1] < hi}),
                            "expectancy_pct": float(r.mean()), "win_rate": float((r > 0).mean()),
                            "profit_factor": float(r[r > 0].sum() / -r[r < 0].sum()) if (r < 0).any() else None})
    grid = []
    for k, x, hold, ad in GRID:
        sig, lim, hd = st.bnf2(m, mask, k, x, hold, ad)
        row = {"k": k, "x": x, "hold": hold, "adaptive": ad, "base": (k, x, hold, ad) == st.BNF2_BASE}
        for slip in (0.0005, 0.0010):
            tr, sret, cnt = st.run_signals(m, sig, None, hd, start_i=si, slippage=slip, limit=lim)
            st.attach_bench(tr, *bn, "bret_n", daily=False)
            st.attach_bench(tr, *bt, "bret_t", daily=False)
            row["x1" if slip == 0.0005 else "x2"] = stats(tr, sret, cnt, m, si)
        grid.append(row)
    log(f"{uni}: grid {len(grid)}")
    # 資金あり（資産の10%ずつ・最大10銘柄・1株単位・空き資金は現金）：基本形と旧BNF、ヘッジ・1日の新規上限の有無
    tp = ia.load_topix()
    topix_ret = tp["close"].reindex(m.cal).ffill().pct_change().fillna(0.0).to_numpy()
    tv_score = np.nan_to_num(m.tv, nan=0.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        deep_score = np.nan_to_num(-(m.c / st.roll(m.c, 25) - 1), nan=-np.inf)  # 乖離の深い順（本人・フォワード口座と同じ）
    ctx = {"liquid": st.universe_masks(m)["Uliq"]}
    cap = {}
    variants = {"BNF3": st.entry_spec("BNF3", m, mask, ctx), "BNF2": st.entry_spec("BNF2", m, mask, ctx),
                "BNF": st.entry_spec("BNF", m, mask, ctx)}
    for name, spec in variants.items():
        for label, extra, score in (("plain", {}, tv_score), ("deep", {}, deep_score), ("hedge", {"hedge": topix_ret}, tv_score)):
            out = {}
            for slip in (0.0005, 0.0010):
                eq, tr = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], start_i=si, slippage=slip,
                                        stop=spec["stop"], max_pos=10, pos_pct=0.10, lot=1, limit=spec.get("limit"), **extra)
                mt = ia.metrics(eq, st.SPLIT)
                if slip == 0.0005:
                    out = {**mt, **ia.trade_stats([t["pnl"] for t in tr]), "monthly": iz.monthly_equity(eq)}
                else:
                    out["cagr_2x_pct"] = mt["cagr_pct"]
            cap[f"{name}:{label}"] = out
            log(f"{uni} {name}:{label} cagr {out['cagr_pct']} dd {out['max_dd_pct']} sh {out['sharpe']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps({"grid": grid, "capital": cap, "breadth": breadth}, default=ia._json_default))


def merge() -> None:
    res = {f.stem: json.loads(f.read_text()) for f in sorted(OUT.glob("*.json"))}
    b, t = ia.load_1321(), ia.load_topix()
    bench = {"1321": ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT), "TOPIX": ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)}
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "base": st.BNF2_BASE, "benchmarks": bench, "results": res},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log("merged")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
