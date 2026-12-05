"""見直しループ5回目（2026-12-06、事前登録）：エッジ同士を1つの口座で組み合わせる。

ねらい（docs/edges.md）
  - E5 順張りは上昇相場で強く、暴落の日（E2）に大きく負ける → 暴落の日に順張りを手仕舞う（P1・P2）
  - E2 逆張り（投げ売りの日だけ）はほとんどの日に資金が遊ぶ → 順張りと同じ口座で、暴落の日だけ資金を回す（P3・P4）
  - 順張り同士（E5）を合わせて候補を増やす（P5）
  - E1 空売り（当日決済）は信用取引の枠で、買いのポジションと別に上乗せできる（P6・P7）
資金：資産の10%ずつ・最大10銘柄・1株単位・空いているお金は現金（空売りは保有資産を担保に、1銘柄10%・最大5銘柄を上乗せ）。
判定は2段目と同じ：TOPIX・1321 を全期間持ち続けた場合に、全期間・前半・後半・コスト2倍で勝つ。

  uv run python scripts/verify_portfolio.py --universe U300
  uv run python scripts/verify_portfolio.py --merge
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

import verify_loop as vl
import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "portfolio"
PUBLISHED = ROOT / "data" / "published" / "portfolio_verification.json"

T5 = {"base": "TVOTE5", "close": True}
D1 = {"base": "DUKE1", "close": True}
D55 = {"base": "DON55", "close": True}
B3 = {"base": "BNF", "breadth": 0.03}
B10 = {"base": "BNF", "breadth": 0.10}
LV = {"base": "LOWVOL", "close": True}
PORTFOLIOS = {
    "P1 順張り（TVOTE5・引け買い）＋暴落の日に手仕舞い": {"parts": [T5], "panic_exit": True},
    "P2 順張り（DUKE1・引け買い）＋暴落の日に手仕舞い": {"parts": [D1], "panic_exit": True},
    "P3 順張り＋逆張り（投げ売りの日だけ・優先）": {"parts": [B3, T5]},
    "P4 順張り＋逆張り（大きな投げ売りの日だけ・優先）＋低ボラ株": {"parts": [B10, T5, LV]},
    "P5 順張り3本（TVOTE5・DUKE1・DON55、引け買い）": {"parts": [T5, D1, D55]},
    "P6 順張り（TVOTE5・引け買い）＋ストップ高翌日の空売り（上乗せ）": {"parts": [T5], "short": "S_STOPHIGH"},
    "P7 順張り＋逆張り（優先）＋ストップ高翌日の空売り（上乗せ）": {"parts": [B3, T5], "short": "S_STOPHIGH"},
}
D20 = {"base": "DON20", "close": True}
MC = {"base": "MACD", "close": True}
GCc = {"base": "GC", "close": True}
# 6回目（事前登録）：5回目の合格はすべて TVOTE5 を含むので、TVOTE5 を使わない組み合わせでも指数に勝てるかを見る
PORTFOLIOS6 = {
    "Q1 順張り3本（DUKE1・DON55・DON20、引け買い）": {"parts": [D1, D55, D20]},
    "Q2 逆張り（投げ売りの日だけ・優先）＋DUKE1・DON55（引け買い）": {"parts": [B3, D1, D55]},
    "Q3 逆張り（投げ売りの日だけ・優先）＋低ボラ株＋DON20（引け買い）": {"parts": [B3, LV, D20]},
    "Q4 逆張り（投げ売りの日だけ・優先）＋MACD・GC（引け買い）": {"parts": [B3, MC, GCc]},
    "Q5 逆張り（投げ売りの日だけ・優先）＋DUKE1（引け買い）＋暴落の日に手仕舞い": {"parts": [B3, D1], "panic_exit": True},
    "Q6 逆張り（投げ売りの日だけ・優先）＋DUKE1・DON55・DON20（引け買い）": {"parts": [B3, D1, D55, D20]},
}
SETS = {5: PORTFOLIOS, 6: PORTFOLIOS6}


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def run(uni: str, which: int = 5) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    short_mask = masks["U1000"]  # 空売りは貸借銘柄の代わりに上位1000（売りの検証と同じ）
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    score = np.nan_to_num(m.tv, nan=0.0)
    bnf_e = st.entry_spec("BNF", m, mask, ctx)["entries"]
    panic = (bnf_e.sum(axis=1) / np.maximum(1, mask.sum(axis=1))) >= 0.10  # 暴落の日：対象の10%以上が25日線から−20%以下
    out = {}
    for name, cfg in SETS[which].items():
        specs = []
        for k, v in enumerate(cfg["parts"]):
            sp = vl.spec_for(v, m, mask, ctx)
            if cfg.get("panic_exit") and v["base"] != "BNF":  # 暴落の日に手仕舞うのは順張りだけ
                ef = sp["exit_flag"]
                pe = np.repeat(panic[:, None], m.c.shape[1], axis=1)
                sp["exit_flag"] = pe if ef is None else (ef | pe)
            specs.append({**sp, "score": score, "priority": k})
        res = {"parts": [vl.vname(v) for v in cfg["parts"]], "short": cfg.get("short")}
        for slip in (0.0005, 0.0010):
            eq, tr = st.run_capital_multi(m, specs, start_i=si, slippage=slip)
            if cfg.get("short"):
                base = np.zeros(len(m.cal))
                r = eq.pct_change().fillna(0.0).to_numpy()
                base[si:si + len(r)] = r
                sig = st.short_intraday_sig(cfg["short"], m, short_mask)
                eq, _ = st.run_overlay_intraday(m, sig, score, base, start_i=si, slippage=slip, max_pos=5, pos_pct=0.10)
            mt = ia.metrics(eq, st.SPLIT)
            res[str(slip)] = {**mt, **ia.trade_stats([t["pnl"] for t in tr])}
            if slip == 0.0005:
                res["monthly"] = iz.monthly_equity(eq)
                res["by_part"] = {vl.vname(v): sum(1 for t in tr if t["spec"] == k) for k, v in enumerate(cfg["parts"])}
        out[f"{name}@{uni}"] = res
        a = res["0.0005"]
        log(f"{name}@{uni}: 年利 {a['cagr_pct']}（{a['first_half_cagr_pct']}／{a['second_half_cagr_pct']}） 2x {res['0.001']['cagr_pct']} "
            f"DD {a['max_dd_pct']} Sh {a['sharpe']} PF {a.get('profit_factor')}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"set{which}_{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
    rows = []
    for f in sorted(OUT.glob("*.json")):
        for key, r in json.loads(f.read_text()).items():
            a, x = r["0.0005"], r["0.001"]
            g = {"2_cagr_beats_both": bool(beat(a, "cagr_pct")),
                 "3_both_halves_beat_both": bool(beat(a, "first_half_cagr_pct") and beat(a, "second_half_cagr_pct")),
                 "4_beats_both_at_2x": bool(beat(x, "cagr_pct"))}
            rows.append({"key": key, "parts": r["parts"], "short": r["short"], "gates": g, "passed": all(g.values()),
                         "cagr_pct": a["cagr_pct"], "h1_cagr_pct": a["first_half_cagr_pct"], "h2_cagr_pct": a["second_half_cagr_pct"],
                         "cagr_2x_pct": x["cagr_pct"], "max_dd_pct": a["max_dd_pct"], "sharpe": a["sharpe"],
                         "profit_factor": a.get("profit_factor"), "by_part": r.get("by_part"), "monthly": r.get("monthly")})
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": rows},
                                    ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    log(f"merged {len(rows)} passed {sum(r['passed'] for r in rows)}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    ap.add_argument("--set", type=int, default=5)
    a = ap.parse_args()
    if a.universe:
        run(a.universe, a.set)
    if a.merge:
        merge()
