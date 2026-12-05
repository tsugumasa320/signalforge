"""全戦略を「インデックスファンドを持ち続ける」場合と比べる（事前登録 2026-12-05）。

比べる相手: TOPIX（1306）と日経平均（1321）を初日に300万円買って持ち続けた場合（手数料0円）。
戦略側: 300万円から・最大10銘柄・1銘柄10%（ただし1回の注文は20日平均売買代金の1%まで）・1株単位（S株・かぶミニの寄付注文を想定）・片道0.05%（2倍0.10%）。
  ※当初は100株単位だったが、株価が分割調整後のため「買えるか」の判定に未来の情報が混ざると分かり、1株単位に変更（2026-12-05）。候補が多い日は売買代金の多い順。
2通りで回す:
  (a) 現金のまま待つ
  (b) 使っていない資金はTOPIX ETFで持つ（買付・売却のたびにTOPIX ETFを片道0.02%で売買したとみなす）
     → 「インデックスファンドを持ちながら、条件が出たときだけ個別株に乗り換える」形
対象: 翌日の寄りで買う戦略（寄り引け・持ち越し・指値・権利取り・売りは対象外）。
合格（2026-12-05 変更。日本の個人のシストレで定番の2段階）: 1段目＝資金を考えない検証でコスト2倍でも前半・後半とも期待値>0、
2段目＝(a) 現金で回して、TOPIX・1321 を全期間持ち続けた場合に勝つ（全期間・前半・後半の年利が両方を上回り、
コスト2倍でも全期間で上回る）。年利・最大DD・リカバリーファクター・PF・Sharpe も表示。(b) は参考。合格した戦略は2〜3本の組み合わせ（資金を等分）も出す。
当日中に決済する戦略（空売り・寄り引けの買い）も同じ形で回す。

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
ADV_CAP = 0.01  # 1回の注文は20日平均売買代金の1%まで（2026-12-05 追加。元手300万円から始めたときの値）


def recovery_factor(eq) -> float | None:
    """リカバリーファクター＝純利益 ÷ 最大ドローダウン（金額）。"""
    v = np.asarray(eq, dtype=float)
    v = v[np.isfinite(v)]
    if len(v) < 2:
        return None
    dd = float((np.maximum.accumulate(v) - v).max())
    return round(float((v[-1] - v[0]) / dd), 2) if dd > 0 else None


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
            if strat in st.INTRADAY_SHORTS or strat in ("OCGAP3", "OCGAP5"):
                if strat in st.INTRADAY_SHORTS and uni not in st.SHORT_UNIVERSES:
                    continue
                out[f"{strat}@{tag}"] = intraday(m, strat, mask, score, si, sweep, topix)
                log(f"{strat}@{tag}: cash {out[f'{strat}@{tag}']['cash']['cagr_pct']}%  sweep {out[f'{strat}@{tag}']['sweep']['cagr_pct']}%")
                continue
            spec = st.entry_spec(strat, m, mask, ctx)
            if spec is None:
                continue
            kw = {"start_i": si, "max_pos": MAX_POS, "pos_pct": POS_PCT, "stop": spec["stop"], "lot": lot, "adv_cap": ADV_CAP,
                  "limit": spec.get("limit")}
            eq_a2, _ = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S2, **kw)
            eq_a, tr = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S1, **kw)
            eq_b, _ = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S1, sweep=sweep, **kw)
            eq_b2, _ = st.run_capital(m, spec["entries"], score, spec["exit_flag"], spec["hold"], slippage=S2, sweep=sweep,
                                      sweep_slippage=0.0004, **kw)
            out[f"{strat}@{tag}"] = {
                "cash": {**ia.metrics(eq_a, st.SPLIT), **ia.trade_stats([t["pnl"] for t in tr]), "final": round(float(eq_a.iloc[-1]), 0),
                         "recovery_factor": recovery_factor(eq_a), "fund": iz.fund_metrics(eq_a, topix)},
                "sweep": {**ia.metrics(eq_b, st.SPLIT), "final": round(float(eq_b.iloc[-1]), 0), "fund": iz.fund_metrics(eq_b, topix)},
                "sweep_2x": ia.metrics(eq_b2, st.SPLIT), "cash_2x": ia.metrics(eq_a2, st.SPLIT),
                "monthly_cash": iz.monthly_equity(eq_a), "monthly_sweep": iz.monthly_equity(eq_b),
            }
            log(f"{strat}@{tag}: cash {out[f'{strat}@{tag}']['cash']['cagr_pct']}%  sweep {out[f'{strat}@{tag}']['sweep']['cagr_pct']}%")
        (OUT / f"{tag}_{g}.json").write_text(json.dumps(out, default=ia._json_default))


def intraday(m, strat: str, mask, score, si: int, sweep, topix) -> dict:
    """当日中に決済する戦略（寄りで入って引けで出る）。空売りは信用取引、買い（OCGAP）は寄り買い・引け売り。
    (a) 現金：資金は現金のまま、(b) TOPIX：資金は全額TOPIXで持ち、それを担保に当日だけ売買（日中だけなので乗り換え不要）。"""
    if strat in st.INTRADAY_SHORTS:
        sig, d = st.short_intraday_sig(strat, m, mask), -1
    else:  # 当日の寄りで判断するので、1日前にずらして run_overlay_intraday に渡す
        g = st.oc_gap_sig(strat, m, mask)
        sig, d = np.vstack([g[1:], np.zeros((1, g.shape[1]), dtype=bool)]), 1
    zero = np.zeros(len(m.cal))
    kw = {"start_i": si, "max_pos": MAX_POS, "pos_pct": POS_PCT, "direction": d, "adv_cap": ADV_CAP}
    eq_a, tr = st.run_overlay_intraday(m, sig, score, zero, slippage=S1, **kw)
    eq_a2, _ = st.run_overlay_intraday(m, sig, score, zero, slippage=S2, **kw)
    eq_b, _ = st.run_overlay_intraday(m, sig, score, sweep, slippage=S1, **kw)
    eq_b2, _ = st.run_overlay_intraday(m, sig, score, sweep, slippage=S2, **kw)
    return {"cash": {**ia.metrics(eq_a, st.SPLIT), **ia.trade_stats([t["pnl"] for t in tr]), "final": round(float(eq_a.iloc[-1]), 0),
                     "recovery_factor": recovery_factor(eq_a), "fund": iz.fund_metrics(eq_a, topix)},
            "sweep": {**ia.metrics(eq_b, st.SPLIT), "final": round(float(eq_b.iloc[-1]), 0), "fund": iz.fund_metrics(eq_b, topix)},
            "sweep_2x": ia.metrics(eq_b2, st.SPLIT), "cash_2x": ia.metrics(eq_a2, st.SPLIT),
            "monthly_cash": iz.monthly_equity(eq_a), "monthly_sweep": iz.monthly_equity(eq_b)}


def combine(rows: list[dict], gates: dict, curves: dict, top: int = 8) -> list[dict]:
    """合格した戦略を2〜3本組み合わせる（資金を等分して別々に回し、合算する。月末の基準価額で計算）。
    個人のシストレで定番の「複数の戦略（順張りと逆張りなど）を動かして、お金が遊ぶ時間を減らす」形。
    分類が2種類以上・系統が別々の組み合わせだけを作る。"""
    import itertools

    ok = [r for r in rows if gates[r["key"]]["passed"]]
    ok.sort(key=lambda r: -(r["cash"].get("recovery_factor") or 0))
    # 候補：分類（順張り・逆張り・売り…）ごとにリカバリーファクターの上位2本。ほぼ同じルール（同じ戦略の別ユニバース、
    # ストップ高と高値引け+10%）は同じ系統とみなし、1つの組み合わせに2本入れない
    fam = lambda k: k.split("@")[0].replace("S_HICLOSE10", "S_STOPHIGH")
    by_style: dict[str, list[str]] = {}
    for r in ok:
        lst = by_style.setdefault(r["style"], [])
        if len(lst) < 2 and all(fam(x) != fam(r["key"]) for x in lst):
            lst.append(r["key"])
    style_of = {r["key"]: r["style"] for r in ok}
    cand = [k for v in by_style.values() for k in v][:top]
    out = []
    for k in (2, 3):
        for keys in itertools.combinations(cand, k):
            if len({fam(x) for x in keys}) < k or len({style_of[x] for x in keys}) < 2:
                continue
            series = [curves[x]["cash"] for x in keys]
            months = sorted(set.intersection(*[set(c) for c in series]))
            if len(months) < 24:
                continue
            nav = [sum(c[m] / c[months[0]] for c in series) / k for m in months]
            v = np.asarray(nav)
            years = len(months) / 12
            cagr = (v[-1] / v[0]) ** (1 / years) - 1
            dd = float((v / np.maximum.accumulate(v) - 1).min())
            ddamt = float((np.maximum.accumulate(v) - v).max())
            mret = v[1:] / v[:-1] - 1
            out.append({"keys": list(keys), "cagr_pct": round(cagr * 100, 2), "max_dd_pct": round(dd * 100, 2),
                        "recovery_factor": round(float((v[-1] - v[0]) / ddamt), 2) if ddamt > 0 else None,
                        "sharpe_monthly": round(float(mret.mean() / mret.std() * np.sqrt(12)), 3) if mret.std() > 0 else None,
                        "nav": {m: round(float(x * 10000), 0) for m, x in zip(months, nav, strict=True)}})
    out.sort(key=lambda c: -(c["recovery_factor"] or 0))
    return out[:15]


def merge() -> dict:
    b = ia.load_1321()
    nk = st.CAPITAL * b["close"] / b["close"].iloc[0]
    tp = ia.load_topix()
    tx = st.CAPITAL * tp["close"] / tp["close"].iloc[0]
    bn, bt = ia.metrics(nk, st.SPLIT), ia.metrics(tx, st.SPLIT)
    sig = json.loads((ROOT / "data/published/signal_test_verification.json").read_text())
    names = {r["key"]: r for r in sig["results"]}
    sgates = sig.get("gates", {})
    res = {}
    # 2026-12-05: 株価データは分割調整後のため、100株で買えるかの判定に未来の情報が混ざる。
    # 1株単位（単元未満株）の結果だけを正式とし、キーから _1sh を外して載せる。
    for f in sorted(OUT.glob("*_1sh_*.json")):
        res.update({k.replace("_1sh", ""): v for k, v in json.loads(f.read_text()).items()})
    rows, gates, curves = [], {}, {"1321_buy_hold": iz.monthly_equity(nk), "topix_buy_hold": iz.monthly_equity(tx)}
    for key, r in res.items():
        sw, sw2 = r["sweep"], r["sweep_2x"]
        ca, ca2 = r["cash"], r.get("cash_2x") or {}
        beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
        # 2026-12-05 基準（ユーザーの判断）：
        #  1段目：資金を考えない検証で優位性がある（コスト2倍でも前半・後半とも1取引の期待値>0）
        #  2段目：資産の10%ずつ・最大10銘柄・空いているお金は現金で回し、TOPIX・1321 を全期間持ち続けた場合に勝つ
        #         （全期間・前半・後半の年利がどちらの指数も上回り、コスト2倍でも全期間で上回る）
        s1 = (sgates.get(key) or {}).get("gates", {}).get("1_expectancy_positive_both_halves_at_2x", False)
        g = {
            "1_edge_in_signal_test": bool(s1),
            "2_cagr_beats_both": bool(beat(ca, "cagr_pct")),
            "3_both_halves_beat_both": bool(beat(ca, "first_half_cagr_pct") and beat(ca, "second_half_cagr_pct")),
            "4_beats_both_at_2x": bool(beat(ca2, "cagr_pct")),
        }
        gates[key] = {"gates": g, "passed": bool(all(g.values()))}
        n = names.get(key, {})
        uname = n.get("universe_name", "")
        rows.append({"key": key, "name": n.get("name", key), "universe_name": uname, "style": n.get("style", ""),
                     "cash": r["cash"], "sweep": sw, "sweep_2x_cagr_pct": sw2["cagr_pct"],
                     "cash_2x_cagr_pct": ca2.get("cagr_pct")})
        curves[key] = {"cash": r["monthly_cash"], "sweep": r["monthly_sweep"]}
    combos = combine(rows, gates, curves)
    return {"schema_version": 1, "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "benchmarks": {"1321_buy_hold": {**bn, "final": round(float(nk.iloc[-1]), 0), "fund": iz.fund_metrics(nk, tx)},
                           "topix_buy_hold": {**bt, "final": round(float(tx.iloc[-1]), 0), "fund": iz.fund_metrics(tx, tx)}},
            "results": rows, "gates": gates, "monthly_equity": curves, "combos": combos, "doc": __doc__,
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
