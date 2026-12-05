"""TOPIXを持ちっぱなしにしつつ、当日決済の空売りを上乗せした場合を、TOPIX・1321の持ちっぱなしと比べる（事前登録 2026-12-05）。

形: 300万円を全額TOPIX ETF（1306）で持ち、それを担保（代用有価証券）にして、
    シグナルの翌日だけ寄りで空売り・引けで買い戻す。1銘柄＝前日の資産の10%、最大5銘柄、1株単位、売買代金の多い順。
    コスト: 片道0.05%（2倍0.10%）、貸株料1.15%/年（1日分）。TOPIX ETF の売買コスト・信託報酬は0とみなす。
対象: S_STOPHIGH / S_TOPGAIN / S_YORIZOKO と3つの合算（いずれかのシグナル）、ユニバースは上位300・上位1000（貸借銘柄の代わり）。
合格（すべて必要）: 全期間・前半・後半の年率がTOPIXと1321の両方を上回る、コスト2倍でも全期間で両方を上回る、
    最大DDがTOPIX・1321の浅い方より5pt以上深くない。
注意: ストップ高の翌日などは空売り規制・増担保・売り禁で制度信用では売れないことがある（一般信用の在庫次第）。

  uv run python scripts/verify_short_overlay.py
"""
from __future__ import annotations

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

PUBLISHED = ROOT / "data" / "published" / "short_overlay_verification.json"
NAMES = {"S_STOPHIGH": "TOPIX＋ストップ高翌日の空売り", "S_HICLOSE10": "TOPIX＋高値引け+10%翌日の空売り", "S_TOPGAIN": "TOPIX＋前日値上がり上位の空売り",
         "S_YORIZOKO": "TOPIX＋寄り底大陽線翌日の空売り", "S_ALL": "TOPIX＋空売り3種の合算"}


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def main() -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    tp = ia.load_topix()
    base = tp["close"].reindex(m.cal).ffill().pct_change().fillna(0.0).to_numpy()
    topix = tp["close"]
    b = ia.load_1321()
    nk = st.CAPITAL * b["close"] / b["close"].iloc[0]
    tx = st.CAPITAL * topix / topix.iloc[0]
    bn, bt = ia.metrics(nk, st.SPLIT), ia.metrics(tx, st.SPLIT)
    score = np.nan_to_num(m.tv, nan=0.0)
    rows, curves = [], {"1321_buy_hold": iz.monthly_equity(nk), "topix_buy_hold": iz.monthly_equity(tx)}
    base_eq, _ = st.run_overlay_intraday(m, np.zeros(m.c.shape, dtype=bool), score, base, start_i=si, slippage=0.0)
    curves["topix_from_start"] = iz.monthly_equity(base_eq)
    for uni in st.SHORT_UNIVERSES:
        sigs = {k: st.short_intraday_sig(k, m, masks[uni]) for k in st.INTRADAY_SHORTS}
        sigs["S_ALL"] = sigs["S_STOPHIGH"] | sigs["S_HICLOSE10"] | sigs["S_TOPGAIN"] | sigs["S_YORIZOKO"]
        for k, sig in sigs.items():
            eq, tr = st.run_overlay_intraday(m, sig, score, base, start_i=si, slippage=0.0005)
            eq2, _ = st.run_overlay_intraday(m, sig, score, base, start_i=si, slippage=0.0010)
            mt, m2 = ia.metrics(eq, st.SPLIT), ia.metrics(eq2, st.SPLIT)
            beat = lambda a, kk: a[kk] > bn[kk] and a[kk] > bt[kk]
            g = {"1_cagr_beats_both": bool(beat(mt, "cagr_pct")),
                 "2_both_halves_beat_both": bool(beat(mt, "first_half_cagr_pct") and beat(mt, "second_half_cagr_pct")),
                 "3_beats_both_at_2x": bool(beat(m2, "cagr_pct")),
                 "4_max_dd_within_5pt": bool(mt["max_dd_pct"] >= max(bn["max_dd_pct"], bt["max_dd_pct"]) - 5.0)}
            key = f"{k}@{uni}"
            rows.append({"key": key, "name": NAMES[k], "universe": uni, "metrics": mt, "metrics_2x": m2,
                         "trades": ia.trade_stats([t["pnl"] for t in tr]), "fund": iz.fund_metrics(eq, topix),
                         "gates": g, "passed": bool(all(g.values()))})
            curves[key] = iz.monthly_equity(eq)
            log(f"{key}: {mt['cagr_pct']}% H1 {mt['first_half_cagr_pct']} H2 {mt['second_half_cagr_pct']} "
                f"Sh {mt['sharpe']} DD {mt['max_dd_pct']} 2x {m2['cagr_pct']} trades {len(tr)} pass {all(g.values())}")
    out = {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
           "benchmarks": {"1321_buy_hold": bn, "topix_buy_hold": bt, "topix_from_start": ia.metrics(base_eq, st.SPLIT)},
           "results": rows, "monthly_equity": curves, "doc": __doc__, "disclaimer": "本検証は研究目的で、投資助言ではありません。"}
    PUBLISHED.write_text(json.dumps(out, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log("written")


if __name__ == "__main__":
    main()
