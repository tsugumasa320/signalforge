"""見直しループ11回目（2026-12-06、事前登録・ユーザーの判断）：BNF＋広がり3%の「銘柄の選び方」を変える。
根拠と各案の説明は docs/stock_selection_research_2026-12-06.md（文献調査）。入口・出口は変えず、候補の選び方だけを変える。

共通：BNF（25日線乖離−20%以下）を、同時シグナルが対象の3%以上の日だけ、翌日寄りで買う。終値が25日線以上で翌寄りに売り、最大10日。
空き資金は1321（sweep_oc：寄りの値段で売り買い、片道0.02%、コスト2倍の検証では0.04%）。1株単位、売買代金の1%まで。
最大10銘柄（各10%）と最大5銘柄（各20%）の両方で出す。月次時点の上位300／上位1000、2016-12-01〜。

  V0 売買代金順（10回目の S4、比べる相手）
  U1 業種内で相対的に深く売られた順：直近5営業日のリターン − 同じ業種（東証33業種、対象銘柄の平均）の同期間リターン の小さい順。
     足切り：売買代金（20日平均）≥5億円。同じ業種は1日2銘柄まで（業種が不明な銘柄はそれぞれ別の業種として扱う）
  U2 個別ニュースの代理で除外：直近20営業日（当日を含む）に、その銘柄の1日の値動きが−8%以下で、
     同じ日の対象銘柄の値動きの中央値が−1%より上だった日がある銘柄を除く。順位は売買代金順
  U3 財務難の代理で除外：当時の株価（分割前に戻した値）<200円、または直近250営業日の騰落率≤−60%、
     または直近60営業日の日次リターンの標準偏差がその日の対象銘柄の上位5%、のどれかに当たる銘柄を除く。順位は売買代金順
  U4 U1 の順位をその日の候補の中で5段階に分け、同じ段階の中では直近60営業日の標準偏差が大きい順（U1 の足切り・業種上限も同じ）
  U5 同時シグナルが対象の3%以上5%未満の日は、その日の候補を売買代金順の上位3銘柄までに減らす（5%以上の日は減らさない）
  C  U1＋U2＋U3（順位は U1、U2・U3 で除外）

判定（結果を見る前に固定）：同じ対象・同じ最大銘柄数の V0 と比べて
  ① 実際に買った取引の1取引の平均リターンが、全期間・前半（〜2020）・後半（2021〜）とも V0 を上回る
  ② 勝率が、全期間・前半・後半とも V0 を上回る
  ③ 資金ありの年利（全期間）が V0 を下回らない
  の3つすべてで「改善」。あわせて、1321・TOPIX の持ち続けに対する2段目の判定（10回目と同じ）と、2025年末までの年利も出す。
U2 の確認：決算日が10年分ある銘柄（data/alt/earnings で2016-12〜2026-11に30回以上）について、V0 で買った取引を
「買う前10営業日以内に決算発表があったか」で分け、平均リターンと U2 の除外との重なりを出す。
試行数：7通り×2対象×2（最大10／5銘柄）＝28。

  uv run python scripts/verify_bnf8.py --universe U300
  uv run python scripts/verify_bnf8.py --universe U1000
  uv run python scripts/verify_bnf8.py --merge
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

import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf8"
PUBLISHED = ROOT / "data" / "published" / "bnf8_verification.json"
CUT_2025 = pd.Timestamp("2026-01-01")


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def rolling_any(x: np.ndarray, k: int) -> np.ndarray:
    return st.roll(x.astype(np.float32), k, "max", minp=1) > 0


def sector_cap(entries: np.ndarray, score: np.ndarray, sec_id: np.ndarray, cap: int = 2) -> np.ndarray:
    """日ごとに、score の高い順に同じ業種は cap 銘柄まで残す。"""
    out = np.zeros_like(entries)
    for i in np.where(entries.any(axis=1))[0]:
        cand = np.where(entries[i])[0]
        cand = cand[np.argsort(-np.nan_to_num(score[i, cand], nan=-np.inf))]
        seen: dict[int, int] = {}
        for j in cand:
            s = int(sec_id[j])
            if seen.get(s, 0) < cap:
                out[i, j] = True
                seen[s] = seen.get(s, 0) + 1
    return out


def top_k_on(entries: np.ndarray, score: np.ndarray, days: np.ndarray, k: int) -> np.ndarray:
    """days が True の日は、候補を score の上位 k 銘柄までに減らす。"""
    out = entries.copy()
    for i in np.where(days & entries.any(axis=1))[0]:
        cand = np.where(entries[i])[0]
        if len(cand) > k:
            keep = cand[np.argsort(-np.nan_to_num(score[i, cand], nan=-np.inf))[:k]]
            out[i] = False
            out[i, keep] = True
    return out


def tier_score(entries: np.ndarray, primary: np.ndarray, secondary: np.ndarray) -> np.ndarray:
    """その日の候補の中で primary を5段階に分け、段階の中は secondary の大きい順。"""
    out = np.full(entries.shape, -np.inf)
    for i in np.where(entries.any(axis=1))[0]:
        cand = np.where(entries[i])[0]
        p = np.nan_to_num(primary[i, cand], nan=-np.inf)
        rank = pd.Series(p).rank(pct=True, method="first").to_numpy()  # 大きいほど良い
        tier = np.minimum(4, (rank * 5).astype(int) - (rank * 5 == (rank * 5).astype(int)).astype(int))
        sec = np.nan_to_num(secondary[i, cand], nan=0.0)
        out[i, cand] = tier * 10.0 + np.clip(sec, 0, 1)
    return out


def trade_metrics(trades: list[dict], cal: pd.DatetimeIndex) -> dict:
    def f(ts):
        r = np.array([t["ret"] for t in ts], dtype=float)
        pnl = np.array([t["pnl"] for t in ts], dtype=float)
        if not len(r):
            return {"trades": 0, "mean_ret_pct": None, "win_rate": None, "profit_factor": None}
        gl = -pnl[pnl < 0].sum()
        return {"trades": int(len(r)), "mean_ret_pct": round(float(r.mean()) * 100, 3), "win_rate": round(float((r > 0).mean()), 3),
                "profit_factor": round(float(pnl[pnl > 0].sum() / gl), 3) if gl > 0 else None,
                "median_ret_pct": round(float(np.median(r)) * 100, 3), "worst_ret_pct": round(float(r.min()) * 100, 2)}
    h1 = [t for t in trades if cal[t["entry_i"]] < st.SPLIT]
    h2 = [t for t in trades if cal[t["entry_i"]] >= st.SPLIT]
    return {"all": f(trades), "h1": f(h1), "h2": f(h2)}


def cagr_until(eq: pd.Series, end: pd.Timestamp) -> float | None:
    e = eq[eq.index < end]
    if len(e) < 2:
        return None
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    return round(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, 2)


def earnings_dates(m) -> dict[int, np.ndarray]:
    out = {}
    pos = {t: j for j, t in enumerate(m.tickers)}
    for f in (ROOT / "data/alt/earnings").glob("*.json"):
        try:
            d = json.loads(f.read_text())
        except Exception:
            continue
        ds = [x for x in d.get("event_dates", []) if isinstance(x, str) and "2016-12" <= x <= "2026-11-30"]
        t = d.get("ticker")
        if len(ds) >= 30 and t in pos:
            out[pos[t]] = np.array(sorted(pd.to_datetime(ds).values))
    return out


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    nmem = np.maximum(1, mask.sum(axis=1))
    with np.errstate(invalid="ignore", divide="ignore"):
        c = m.c
        r1 = c / st.shift(c, 1) - 1
        r5 = c / st.shift(c, 5) - 1
        r250 = c / st.shift(c, 250) - 1
        sd60 = st.roll(r1, 60, "std")
        med = np.nanmedian(np.where(mask, r1, np.nan), axis=1)
        sd_rank = pd.DataFrame(np.where(mask, sd60, np.nan)).rank(axis=1, pct=True).to_numpy()
    tv = np.nan_to_num(m.tv, nan=0.0)
    # 業種
    sectors = {r["ticker"]: r.get("sector_tse", "") for r in json.loads((ROOT / "config/forward/universe.json").read_text())["stocks"]}
    names = sorted({s for s in sectors.values() if s})
    sec_id = np.array([names.index(sectors[t]) if sectors.get(t) in names else 1000 + j for j, t in enumerate(m.tickers)])
    sec_r5 = np.full(c.shape, np.nan)
    for s in range(len(names)):
        idx = np.where(sec_id == s)[0]
        if len(idx):
            with np.errstate(invalid="ignore"):
                mean = np.nanmean(np.where(mask[:, idx], r5[:, idx], np.nan), axis=1)
            sec_r5[:, idx] = mean[:, None]
    rel5 = r5 - np.where(np.isfinite(sec_r5), sec_r5, r5)  # 業種が不明なら0（相対の下げなし）
    s_u1 = np.nan_to_num(-rel5, nan=-np.inf)

    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / nmem
    e0 = base["entries"] & (share >= 0.03)[:, None]
    exit_flag = base["exit_flag"]
    liquid = tv >= 5e8
    idio = st._b(r1 <= -0.08) & (med > -0.01)[:, None]
    news_ex = rolling_any(idio, 20)
    with np.errstate(invalid="ignore"):
        distress = st._b(c * m.rf < 200) | st._b(r250 <= -0.60) | st._b(sd_rank >= 0.95)

    e_u1 = sector_cap(e0 & liquid, s_u1, sec_id)
    variants = {
        "V0 売買代金順": (e0, tv),
        "U1 業種内の相対下落順": (e_u1, s_u1),
        "U2 個別ニュース代理を除外": (e0 & ~news_ex, tv),
        "U3 財務難代理を除外": (e0 & ~distress, tv),
        "U4 U1の5段階内で高ボラ順": (e_u1, tier_score(e_u1, s_u1, np.nan_to_num(sd60, nan=0.0))),
        "U5 弱い投げ売りの日は3銘柄まで": (top_k_on(e0, tv, (share >= 0.03) & (share < 0.05), 3), tv),
        "C U1＋U2＋U3": (sector_cap(e0 & liquid & ~news_ex & ~distress, s_u1, sec_id), s_u1),
    }
    out = {}
    v0_trades = None
    for name, (e, score) in variants.items():
        for mp in (10, 5):
            res = {"name": name, "max_pos": mp, "signal_days": int(e.any(axis=1)[si:].sum()), "signals": int(e[si:].sum())}
            for slip in (0.0005, 0.0010):
                eq, ctr = st.run_capital(m, e, score, exit_flag, 10, start_i=si, slippage=slip, max_pos=mp, pos_pct=1 / mp, lot=1,
                                         adv_cap=0.01, sweep_oc=bn, sweep_slippage=slip * 0.4)
                res[f"tr_{slip}"] = trade_metrics(ctr, m.cal)
                res[f"s2_{slip}"] = {**ia.metrics(eq, st.SPLIT), "cagr_to_2025": cagr_until(eq, CUT_2025)}
                if slip == 0.0005:
                    res["monthly"] = iz.monthly_equity(eq)
                    if name.startswith("V0") and mp == 10:
                        v0_trades = ctr
            out[f"{name}|{mp}"] = res
            t, s2 = res["tr_0.0005"], res["s2_0.0005"]
            log(f"{name}・最大{mp}@{uni}: 取引{t['all']['trades']} 平均{t['all']['mean_ret_pct']}%（{t['h1']['mean_ret_pct']}／{t['h2']['mean_ret_pct']}） "
                f"勝率{t['all']['win_rate']}（{t['h1']['win_rate']}／{t['h2']['win_rate']}） PF{t['all']['profit_factor']} | 年利 {s2['cagr_pct']}"
                f"（{s2['first_half_cagr_pct']}／{s2['second_half_cagr_pct']}） 〜2025 {s2['cagr_to_2025']} DD {s2['max_dd_pct']} Sh {s2['sharpe']}")
    # U2 の確認：決算日がある銘柄で
    ed = earnings_dates(m)
    near, far, near_ex, far_ex = [], [], 0, 0
    for t in v0_trades or []:
        j = t["ticker_i"]
        if j not in ed:
            continue
        sig_i = t["entry_i"] - 1
        lo = m.cal[max(0, sig_i - 9)]
        hit = bool(((ed[j] >= np.datetime64(lo)) & (ed[j] <= np.datetime64(m.cal[sig_i]))).any())
        (near if hit else far).append(t["ret"])
        if news_ex[sig_i, j]:
            near_ex += hit
            far_ex += not hit
    out["_earnings_check"] = {"tickers_with_dates": len(ed), "trades_near_earnings": len(near), "trades_not_near": len(far),
                              "mean_ret_near_pct": round(float(np.mean(near)) * 100, 3) if near else None,
                              "mean_ret_not_near_pct": round(float(np.mean(far)) * 100, 3) if far else None,
                              "win_near": round(float(np.mean(np.array(near) > 0)), 3) if near else None,
                              "win_not_near": round(float(np.mean(np.array(far) > 0)), 3) if far else None,
                              "u2_excluded_near": int(near_ex), "u2_excluded_not_near": int(far_ex)}
    log(f"決算日の確認@{uni}: {out['_earnings_check']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    b, t = ia.load_1321(), ia.load_topix()
    b, t = b[b.index >= st.START], t[t.index >= st.START]
    bn = ia.metrics(3e6 * b["close"] / b["close"].iloc[0], st.SPLIT)
    bt = ia.metrics(3e6 * t["close"] / t["close"].iloc[0], st.SPLIT)
    beat = lambda a, k: (a.get(k) is not None) and a[k] > bn[k] and a[k] > bt[k]
    gt = lambda a, b_: a is not None and b_ is not None and a > b_
    results = {}
    for f in sorted(OUT.glob("*.json")):
        data = json.loads(f.read_text())
        rows = []
        for key, r in data.items():
            if key.startswith("_"):
                continue
            v0 = data[f"V0 売買代金順|{r['max_pos']}"]
            tr, t0 = r["tr_0.0005"], v0["tr_0.0005"]
            s2, s2x = r["s2_0.0005"], r["s2_0.001"]
            vs_v0 = {"1_mean_ret_all_halves": all(gt(tr[h]["mean_ret_pct"], t0[h]["mean_ret_pct"]) for h in ("all", "h1", "h2")),
                     "2_win_rate_all_halves": all(gt(tr[h]["win_rate"], t0[h]["win_rate"]) for h in ("all", "h1", "h2")),
                     "3_cagr_not_lower": s2["cagr_pct"] >= v0["s2_0.0005"]["cagr_pct"]}
            vs_index = {"cagr_beats_both": bool(beat(s2, "cagr_pct")),
                        "both_halves_beat_both": bool(beat(s2, "first_half_cagr_pct") and beat(s2, "second_half_cagr_pct")),
                        "beats_both_at_2x": bool(beat(s2x, "cagr_pct"))}
            rows.append({"name": r["name"], "max_pos": r["max_pos"], "improved_vs_v0": (not r["name"].startswith("V0")) and all(vs_v0.values()),
                         "vs_v0": vs_v0, "beats_index": all(vs_index.values()), "vs_index": vs_index,
                         "signal_days": r["signal_days"], "signals": r["signals"], "trades": tr,
                         "cagr_pct": s2["cagr_pct"], "h1_cagr_pct": s2["first_half_cagr_pct"], "h2_cagr_pct": s2["second_half_cagr_pct"],
                         "cagr_to_2025": s2["cagr_to_2025"], "cagr_2x_pct": s2x["cagr_pct"], "max_dd_pct": s2["max_dd_pct"],
                         "sharpe": s2["sharpe"], "monthly": r.get("monthly")})
        results[f.stem] = {"rows": rows, "earnings_check": data.get("_earnings_check")}
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "benchmarks": {"1321": bn, "TOPIX": bt}, "results": results},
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
