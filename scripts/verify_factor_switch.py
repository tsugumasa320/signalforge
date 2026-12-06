"""見直しループ21回目（2026-12-06、事前登録・ユーザーの判断）：時期による使い分け。毎月、過去の成績が一番良い戦略に乗り換える（ファクターモメンタム）。

背景：バリュー（16回目）と低ボラ（20回目）は2016〜2020年に弱く2021年以降に強い。BNF＋広がり（S4）は前半も1321並み。
「直近で勝っているものはしばらく勝ち続けやすい」（ファクターモメンタム）という研究に沿い、事前に決めた機械的なルールで使い分けを試す。

乗り換え先（どれも既存の検証の月末の資産、片道0.05%込み）：
  1321  1321を持ち続ける
  VAL   16回目の Y20（配当利回りの上位20、月次）
  LOW   20回目の LV50（60日ボラの小さい50銘柄、月次）
  BNF   10回目の S4（BNF＋広がり3%・空き資金は1321）
ルール：月末に、各戦略の過去 K か月のリターンを比べ、一番高い戦略を翌月持つ。K か月分の履歴がそろうまでは1321。
  M12  K=12（主案）
  M6   K=6
乗り換えた月は、その月のリターンから0.2%を引く（売りと買いの片道0.05%×2を大きめに見たもの。コスト2倍は0.4%）。
近似：乗り換え先の口座の月末の保有をそのまま引き継げるものとする（S4 の保有中の銘柄も含めて）。
比べる相手：1321、4つを25%ずつ持って毎月戻すもの（EQ、単純な分散）。

判定（結果を見る前に固定）：月次で計算した ① 年利が1321を全期間・前半（〜2020）・後半（2021〜）とも上回り、コスト2倍の全期間でも上回る
② Sharpe が1321を上回る ③ Sharpe が EQ を上回る（使い分けが単純な分散より良い）。上位300と上位1000の両方で満たしたらフォワードテストの候補。
試行数：2通り×2対象＝4。切り替わりは10年で実質1回なので、合格しても偶然の可能性が大きい。

  uv run python scripts/verify_factor_switch.py
"""
from __future__ import annotations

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

from signalforge.research import index_anomalies as ia
from signalforge.research import signal_test as st

PUBLISHED = ROOT / "data" / "published" / "factor_switch_verification.json"
RULES = {"M12": 12, "M6": 6}
COST = 0.002


def sleeve(path: str, key_prefix: str) -> pd.Series:
    d = json.loads((ROOT / path).read_text())
    k = next(k for k in d if k.startswith(key_prefix))
    mo = pd.Series(d[k]["monthly"], dtype=float)
    mo.index = pd.PeriodIndex(mo.index, freq="M")
    return mo


def monthly_returns(eq: pd.Series) -> pd.Series:
    return pd.concat([pd.Series([3e6], index=[eq.index[0] - 1]), eq]).pct_change().dropna()


def stats(r: pd.Series) -> dict:
    def cagr(x: pd.Series) -> float:
        return round(((1 + x).prod() ** (12 / len(x)) - 1) * 100, 2) if len(x) else float("nan")
    eq = (1 + r).cumprod()
    split = pd.Period(st.SPLIT, freq="M")
    return {"cagr_pct": cagr(r), "first_half_cagr_pct": cagr(r[r.index < split]), "second_half_cagr_pct": cagr(r[r.index >= split]),
            "sharpe": round(float(r.mean() / r.std() * np.sqrt(12)), 3), "max_dd_pct": round(float((eq / eq.cummax() - 1).min()) * 100, 2)}


def switch(rets: pd.DataFrame, k: int, cost: float) -> tuple[pd.Series, pd.Series]:
    out, held = [], []
    prev = "1321"
    for t in range(len(rets)):
        if t >= k:
            past = (1 + rets.iloc[t - k:t]).prod() - 1
            pick = str(past.idxmax())
        else:
            pick = "1321"
        r = float(rets.iloc[t][pick])
        if pick != prev:
            r -= cost
        out.append(r)
        held.append(pick)
        prev = pick
    return pd.Series(out, index=rets.index), pd.Series(held, index=rets.index)


def main() -> None:
    b = ia.load_1321()
    b = b[b.index >= st.START]["close"]
    bm = b.resample("ME").last()
    bm.index = bm.index.to_period("M")
    b_eq = 3e6 * bm / b.iloc[0]
    results, cand = {}, {}
    for uni in ("U300", "U1000"):
        eqs = {"1321": b_eq, "VAL": sleeve(f"out/value_div/{uni}.json", "Y20"), "LOW": sleeve(f"out/lowvol_broad/{uni}.json", "LV50"),
               "BNF": sleeve(f"out/bnf7/{uni}.json", "S4")}
        rets = pd.DataFrame({k: monthly_returns(v) for k, v in eqs.items()}).dropna()
        base = {k: stats(rets[k]) for k in rets}
        eq_blend = rets.mean(axis=1)
        base["EQ"] = stats(eq_blend)
        res = {"period": f"{rets.index[0]}〜{rets.index[-1]}", "months": len(rets), "sleeves": base, "rules": {}}
        v8.log(f"{uni}: 期間 {res['period']} | " + " ".join(f"{k} {v['cagr_pct']}%（{v['first_half_cagr_pct']}／{v['second_half_cagr_pct']}） Sh {v['sharpe']} DD {v['max_dd_pct']}"
                                                         for k, v in base.items()))
        for name, k in RULES.items():
            r1, held = switch(rets, k, COST)
            r2, _ = switch(rets, k, COST * 2)
            s1, s2 = stats(r1), stats(r2)
            b1 = base["1321"]
            g1 = all(s1[x] > b1[x] for x in ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct")) and s2["cagr_pct"] > b1["cagr_pct"]
            g2 = s1["sharpe"] > b1["sharpe"]
            g3 = s1["sharpe"] > base["EQ"]["sharpe"]
            share = held.value_counts(normalize=True).round(3).to_dict()
            switches = int((held != held.shift()).sum() - 1)
            by_year = held.groupby(held.index.year).agg(lambda x: x.value_counts().idxmax()).to_dict()
            res["rules"][name] = {**s1, "cagr_2x_pct": s2["cagr_pct"], "beats_1321": bool(g1), "sharpe_beats_1321": bool(g2),
                                  "sharpe_beats_eq": bool(g3), "time_share": share, "switches": switches, "main_holding_by_year": by_year,
                                  "held": {str(p): h for p, h in held.items()}}
            cand.setdefault(name, []).append(bool(g1 and g2 and g3))
            v8.log(f"{name}@{uni}: 年利 {s1['cagr_pct']}（{s1['first_half_cagr_pct']}／{s1['second_half_cagr_pct']}） 2x {s2['cagr_pct']} Sh {s1['sharpe']} "
                   f"DD {s1['max_dd_pct']} | 判定 1321超 {g1} Sh>1321 {g2} Sh>EQ {g3} | 乗り換え {switches}回 割合 {share} 年ごと {by_year}")
        results[uni] = res
    fc = [k for k, v in cand.items() if all(v)]
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__, "results": results,
                                     "forward_candidates": fc}, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"forward candidates = {fc}")


if __name__ == "__main__":
    main()
