"""見直しループ22回目（2026-12-06、事前登録・ユーザーの判断）：小型株でやり直す。資金が少ない個人は、機関が買えない小型株で有利かもしれない。

研究では、決算後のドリフト・短期の逆張り・低ボラは小型株や流動性の低い株で強い（docs/x_investor_research_2026-12-06.md、
docs/stock_selection_research_2026-12-06.md）。これまでの検証は売買代金の上位300・1000だった。
対象：Umid（売買代金の順位301〜1000位、約700銘柄）と Usmall（1001位以下で売買代金1千万円以上、約1,440銘柄）。月末の売買代金で決める（時点）。

注意（生存者バイアス）：データにあるのは今も上場している銘柄だけで、上場廃止した銘柄がない。小型株ほど廃止が多く、成績が良く出やすい。
そのため判定を厳しくする（1321より年3%以上の上乗せを求める）。

コスト（小型株は売買の差が大きいので上げる）：Umid 片道0.10%、Usmall 片道0.20%（コスト2倍はそれぞれ0.20%・0.40%）。1321 は片道0.02%。
1株単位、等金額。月次・週次の案は、売買代金（20日平均）5千万円以上、異常値でない銘柄から選ぶ。

案（結果を見る前に固定）：
  BNF   BNF（25日線乖離−20%以下）を、その対象の同時シグナルが3%以上の日だけ翌日寄りで買う。25日線回復で翌寄りに売る、最大10日。
        空き資金は1321（sweep_oc）、最大10銘柄×各10%、1銘柄は売買代金の1%まで、候補が多い日は売買代金順（10回目の S4 と同じ形）
  VAL   月末に配当利回り（直近365日の配当÷当時の株価、10%以上は除外）の高い20銘柄、翌寄りで入れ替え（16回目の Y20 と同じ形）
  LOW   月末に60営業日ボラの小さい50銘柄、翌寄りで入れ替え（20回目の LV50 と同じ形）
  WREV  週末（その週の最終営業日）に、直近5営業日のリターンが低い20銘柄を選び、翌営業日の寄りで入れ替え（週次リバーサル。新しい案）

判定（結果を見る前に固定）：① 年利が1321を全期間・前半（〜2020）・後半（2021〜）とも3%以上上回る ② コスト2倍の全期間でも1321を上回る
③ Sharpe（日次）が1321を上回る。対象ごとに判定し、満たしたら「小型株の候補」。生存者バイアスがあるため、合格してもフォワードテストで確かめるまで採用しない。
試行数：4通り×2対象＝8。

  uv run python scripts/verify_smallcap.py --universe Umid
  uv run python scripts/verify_smallcap.py --universe Usmall
  uv run python scripts/verify_smallcap.py --merge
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
sys.path.insert(0, str(ROOT / "scripts"))

import verify_bnf8 as v8
import verify_signal_test as vst
import verify_value_div as vd

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "smallcap"
PUBLISHED = ROOT / "data" / "published" / "smallcap_verification.json"
SLIP = {"Umid": 0.0010, "Usmall": 0.0020}
MIN_TV = 5e7


def week_ends(cal: pd.DatetimeIndex, start_i: int) -> list[int]:
    wk = cal.to_period("W")
    return [i for i in range(start_i, len(cal) - 1) if wk[i] != wk[i + 1]]


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    tv = np.nan_to_num(m.tv, nan=0.0)
    ok = mask & (tv >= MIN_TV) & ~st.glitch(m)
    with np.errstate(invalid="ignore", divide="ignore"):
        r1 = m.c / st.shift(m.c, 1) - 1
        r5 = m.c / st.shift(m.c, 5) - 1
    vol60 = st.roll(r1, 60, "std", minp=50)
    y = vd.ttm_yield(m)
    mes = vd.month_ends(m.cal, si - 1)
    wes = week_ends(m.cal, si - 1)
    out = {}
    slip0 = SLIP[uni]

    def pick(rows: list[int], valid: np.ndarray, key: np.ndarray, n: int, asc: bool) -> dict[int, list[int]]:
        tg = {}
        for i in rows:
            cand = np.where(valid[i] & np.isfinite(key[i]))[0]
            order = np.argsort(key[i, cand] if asc else -key[i, cand])
            tg[i] = [int(j) for j in cand[order][:n]]
        return tg

    portfolios = {
        "VAL": (pick(mes, ok & np.isfinite(y) & (y > 0) & (y < 0.10), y, 20, False), 20),
        "LOW": (pick(mes, ok & (vol60 > 0), vol60, 50, True), 50),
        "WREV": (pick(wes, ok, r5, 20, True), 20),
    }
    for name, (targets, n_pick) in portfolios.items():
        vd.NTARGET[0] = n_pick
        res = {"name": name}
        for tag, sl in (("1x", slip0), ("2x", slip0 * 2)):
            eq, info = vd.simulate(m, targets, si, sl)
            res[tag] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025), **info}
            if tag == "1x":
                res["monthly"] = iz.monthly_equity(eq)
        out[name] = res
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    e0 = base["entries"] & (share >= 0.03)[:, None]
    res = {"name": "BNF", "signal_days": int(e0.any(axis=1)[si:].sum())}
    for tag, sl in (("1x", slip0), ("2x", slip0 * 2)):
        eq, ctr = st.run_capital(m, e0, tv, base["exit_flag"], 10, start_i=si, slippage=sl, max_pos=10, pos_pct=0.1, lot=1, adv_cap=0.01,
                                 sweep_oc=bn, sweep_slippage=0.0002 if tag == "1x" else 0.0004)
        res[tag] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": v8.cagr_until(eq, v8.CUT_2025)}
        res[f"trades_{tag}"] = v8.trade_metrics(ctr, m.cal)
        if tag == "1x":
            res["monthly"] = iz.monthly_equity(eq)
    out["BNF"] = res
    for name, r in out.items():
        a = r["1x"]
        extra = f" 回転 {a.get('annual_turnover')}" if "annual_turnover" in a else f" 取引 {r['trades_1x']['all']['trades']} 平均 {r['trades_1x']['all']['mean_ret_pct']}% 勝率 {r['trades_1x']['all']['win_rate']}"
        v8.log(f"{name}@{uni}: 年利 {a['cagr_pct']}（{a['first_half_cagr_pct']}／{a['second_half_cagr_pct']}） 2x {r['2x']['cagr_pct']} 〜2025 {a['cagr_to_2025']} "
               f"DD {a['max_dd_pct']} Sh {a['sharpe']}（{a['first_half_sharpe']}／{a['second_half_sharpe']}）{extra}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b = ia.load_1321()
    b = b[b.index >= st.START]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    keys = ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct")
    results, cands = {}, []
    for f in sorted(OUT.glob("*.json")):
        rows = []
        for name, r in json.loads(f.read_text()).items():
            a, x = r["1x"], r["2x"]
            g = all(a[k] >= bn[k] + 3.0 for k in keys) and x["cagr_pct"] > bn["cagr_pct"] and a["sharpe"] > bn["sharpe"]
            if g:
                cands.append(f"{name}@{f.stem}")
            rows.append({"name": name, "passes": bool(g), **{k: a[k] for k in (*keys, "max_dd_pct", "sharpe", "first_half_sharpe", "second_half_sharpe",
                                                                            "cagr_to_2025")},
                         "cagr_2x_pct": x["cagr_pct"], "annual_turnover": a.get("annual_turnover"),
                         "trades": r.get("trades_1x"), "monthly": r["monthly"]})
        results[f.stem] = rows
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__, "benchmark_1321": bn,
                                     "results": results, "candidates": cands}, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: small-cap candidates = {cands}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=("Umid", "Usmall"))
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
