"""全戦略を「インデックスファンドを持ち続ける」場合と比べる（事前登録 2026-12-05）。

比べる相手: TOPIX（1306）と日経平均（1321）を初日に300万円買って持ち続けた場合（手数料0円）。
戦略側: 300万円・最大10銘柄・1銘柄10%・1株単位（S株・かぶミニの寄付注文を想定）・片道0.05%（2倍0.10%）。
  ※当初は100株単位だったが、株価が分割調整後のため「買えるか」の判定に未来の情報が混ざると分かり、1株単位に変更（2026-12-05）。候補が多い日は売買代金の多い順。
2通りで回す:
  (a) 現金のまま待つ
  (b) 使っていない資金はTOPIX ETFで持つ（買付・売却のたびにTOPIX ETFを片道0.02%で売買したとみなす）
     → 「インデックスファンドを持ちながら、条件が出たときだけ個別株に乗り換える」形
対象: 翌日の寄りで買う戦略（寄り引け・持ち越し・指値・権利取り・売りは対象外）。
合格（(b) で判定。すべて必要）: 全期間・前半・後半の年率がTOPIXと1321の両方を上回る、コスト2倍でも全期間の年率が両方を上回る、
最大DDがTOPIX・1321の浅い方より5pt以上深くない。

  uv run python scripts/verify_capital_all.py --universe U300 --group a,b1   # verify_signal_test と同じ区切り
  uv run python scripts/verify_capital_all.py --merge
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

OUT = ROOT / "out" / "capital_all"
PUBLISHED = ROOT / "data" / "published" / "capital_all_verification.json"
S1, S2 = 0.0005, 0.0010
MAX_POS, POS_PCT = 10, 0.10


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def run(uni: str, groups: list[str], lot: int = 100) -> None:
    tag = uni if lot == st.LOT else f"{uni}_1sh"
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    tp = ia.load_topix()
    sweep = tp["close"].reindex(m.cal).ffill().pct_change().fillna(0.0).to_numpy()
    topix = tp["close"]
    score = np.nan_to_num(m.tv, nan=0.0)
    for g in groups:
        out = {}
        for strat in st.GROUPS[g]:
            spec = st.entry_spec(strat, m, mask, ctx)
            if spec is None:
                continue
            kw = {"start_i": si, "max_pos": MAX_POS, "pos_pct": POS_PCT, "stop": spec["stop"], "lot": lot}
            eq_a, tr = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S1, **kw)
            eq_b, _ = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S1, sweep=sweep, **kw)
            eq_b2, _ = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S2, sweep=sweep,
                                      sweep_slippage=0.0004, **kw)
            out[f"{strat}@{tag}"] = {
                "cash": {**ia.metrics(eq_a, st.SPLIT), **ia.trade_stats([t["pnl"] for t in tr]), "final": round(float(eq_a.iloc[-1]), 0),
                         "fund": iz.fund_metrics(eq_a, topix)},
                "sweep": {**ia.metrics(eq_b, st.SPLIT), "final": round(float(eq_b.iloc[-1]), 0), "fund": iz.fund_metrics(eq_b, topix)},
                "sweep_2x": ia.metrics(eq_b2, st.SPLIT),
                "monthly_cash": iz.monthly_equity(eq_a), "monthly_sweep": iz.monthly_equity(eq_b),
            }
            log(f"{strat}@{tag}: cash {out[f'{strat}@{tag}']['cash']['cagr_pct']}%  sweep {out[f'{strat}@{tag}']['sweep']['cagr_pct']}%")
        (OUT / f"{tag}_{g}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> dict:
    b = ia.load_1321()
    nk = st.CAPITAL * b["close"] / b["close"].iloc[0]
    tp = ia.load_topix()
    tx = st.CAPITAL * tp["close"] / tp["close"].iloc[0]
    bn, bt = ia.metrics(nk, st.SPLIT), ia.metrics(tx, st.SPLIT)
    sig = json.loads((ROOT / "data/published/signal_test_verification.json").read_text())
    names = {r["key"]: r for r in sig["results"]}
    res = {}
    # 2026-12-05: 株価データは分割調整後のため、100株で買えるかの判定に未来の情報が混ざる。
    # 1株単位（単元未満株）の結果だけを正式とし、キーから _1sh を外して載せる。
    for f in sorted(OUT.glob("*_1sh_*.json")):
        res.update({k.replace("_1sh", ""): v for k, v in json.loads(f.read_text()).items()})
    rows, gates, curves = [], {}, {"1321_buy_hold": iz.monthly_equity(nk), "topix_buy_hold": iz.monthly_equity(tx)}
    for key, r in res.items():
        sw, sw2 = r["sweep"], r["sweep_2x"]
        beat = lambda a, k: a[k] > bn[k] and a[k] > bt[k]
        g = {
            "1_cagr_beats_both": bool(beat(sw, "cagr_pct")),
            "2_both_halves_beat_both": bool(beat(sw, "first_half_cagr_pct") and beat(sw, "second_half_cagr_pct")),
            "3_beats_both_at_2x": bool(beat(sw2, "cagr_pct")),
            "4_max_dd_within_5pt": bool(sw["max_dd_pct"] >= max(bn["max_dd_pct"], bt["max_dd_pct"]) - 5.0),
        }
        gates[key] = {"gates": g, "passed": bool(all(g.values()))}
        n = names.get(key, {})
        uname = n.get("universe_name", "")
        rows.append({"key": key, "name": n.get("name", key), "universe_name": uname, "style": n.get("style", ""),
                     "cash": r["cash"], "sweep": sw, "sweep_2x_cagr_pct": sw2["cagr_pct"]})
        curves[key] = {"cash": r["monthly_cash"], "sweep": r["monthly_sweep"]}
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "benchmarks": {"1321_buy_hold": {**bn, "final": round(float(nk.iloc[-1]), 0), "fund": iz.fund_metrics(nk, tx)},
                           "topix_buy_hold": {**bt, "final": round(float(tx.iloc[-1]), 0), "fund": iz.fund_metrics(tx, tx)}},
            "results": rows, "gates": gates, "monthly_equity": curves, "doc": __doc__,
            "disclaimer": "本検証は研究目的で、投資助言ではありません。"}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--group", default="a")
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--lot", type=int, default=st.LOT, help="1 で単元未満株（1株単位）")
    a = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    if a.universe:
        run(a.universe, a.group.split(","), a.lot)
    if a.merge:
        PUBLISHED.write_text(json.dumps(merge(), ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
        log("merged")


if __name__ == "__main__":
    main()
