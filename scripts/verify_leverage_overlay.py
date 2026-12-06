"""見直しループ19回目（2026-12-06、事前登録・ユーザーの判断）：レバレッジの上乗せ。ふだんは1321を100%持ち、投げ売りの日だけ信用取引で買い増す。

背景：S4（BNF＋広がり3%・空き資金は1321）は年利が1321より高いが、Sharpe は0.76〜0.80で1321（0.74）とほぼ同じ。
年利の差はリスク（最大DD）を多く取った分で、「1321に同じDDまでレバレッジをかけたもの」に勝てるかは分からない。
エッジのある日（投げ売りの日）だけリスクを増やせば、全期間に一律でレバレッジをかけるより良いかを確かめる。

口座のモデル（信用取引）：
  - 1321 を現物で資産の100%持つ（月初の寄りで100%に戻す、片道0.02%）。
  - 上乗せは信用の買い建て。建てるときに現金は動かず、売ったときに損益が現金に入る。
  - 金利：建玉の買値の合計 × 年2.8% × 暦日数 ÷ 365（制度信用の買い方金利の目安）。現金がマイナスになったら借金として扱い、同じ金利がかかる。
  - 委託保証金維持率 ＝（1321の評価額×80%（代用掛目）＋現金＋建玉の評価損益）÷ 建玉の買値の合計。
    引けで20%を下回ったら追証とみなし、翌日寄りで建玉をすべて決済する（回数を数える）。
  - 個別株の上乗せ：BNF（25日線乖離−20%以下）を翌日寄りで買い、終値が25日線以上になった翌日寄りで売る、最大10日。
    1株単位、1銘柄は売買代金（20日平均）の1%まで、候補が多い日は売買代金順。片道0.05%（コスト2倍は0.10%、1321は0.04%）。
  - 制度信用で買えない銘柄もあるが、上位300・上位1000のほとんどは信用銘柄なので区別しない（楽観側）。

案（結果を見る前に固定）：
  O50   同時シグナル3%以上の日に個別株を上乗せ、最大10銘柄×各5%（合計最大1.5倍）
  O100  同時シグナル3%以上の日に個別株を上乗せ、最大10銘柄×各10%（合計最大2倍）
  O100S 同時シグナル10%以上の日だけ個別株を上乗せ、最大10銘柄×各10%（合計最大2倍）
        ※10%の区切りは14回目の結果を見たあとに決めた（事後）
  I100  同時シグナル3%以上の日の翌日寄りで1321を資産の100%ぶん信用で買い増し、最後のシグナル日から10営業日後の翌日寄りで売る（合計2倍）

比べる相手：1321 を倍率 L で持ち続けるもの（1倍を超える分は信用、月初に倍率を戻す、同じ金利・追証の扱い）。
  L は1.00〜3.00を0.05刻みで動かし、その案と最大DDが同じかより浅いもののうち最大の L（＝同じDDまでレバレッジをかけた1321）。
判定（結果を見る前に固定）：
  ① 年利が「同じDDまでレバレッジをかけた1321」を全期間・前半（〜2020）・後半（2021〜）とも上回り、コスト2倍の全期間でも上回る
  ② Sharpe が1倍の1321を上回る
  ①②を上位300と上位1000の両方で満たしたら、フォワードテストの候補（O100S は事後なので参考）。
試行数：4通り×2対象＝8。

  uv run python scripts/verify_leverage_overlay.py --universe U300
  uv run python scripts/verify_leverage_overlay.py --universe U1000
  uv run python scripts/verify_leverage_overlay.py --merge
"""
from __future__ import annotations

import argparse
import json
import math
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

from signalforge.research import index_anomalies as ia
from signalforge.research import izanami_report as iz
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "leverage_overlay"
PUBLISHED = ROOT / "data" / "published" / "leverage_overlay_verification.json"
RATE = 0.028
HAIRCUT = 0.80
MAINT = 0.20
MAX_HOLD = 10
VARIANTS = {"O50": ("stock", 0.03, 10, 0.05), "O100": ("stock", 0.03, 10, 0.10),
            "O100S": ("stock", 0.10, 10, 0.10), "I100": ("index", 0.03, 1, 1.00)}


def simulate(m, ib: tuple[np.ndarray, np.ndarray], si: int, *, mode: str, signal: np.ndarray | None = None,
             entries: np.ndarray | None = None, exit_flag: np.ndarray | None = None, max_pos: int = 10, pos_pct: float = 0.1,
             lev: float = 1.0, slip: float = 0.0005, islip: float = 0.0002) -> tuple[pd.Series, dict]:
    """mode: "bench"（1321をlev倍で持ち続ける）、"stock"（個別株の上乗せ）、"index"（1321の上乗せ）。"""
    io, ic = ib
    o, h, l, c, tv = m.o, m.h, m.l, m.c, m.tv
    cal = m.cal
    n = len(cal)
    u = 3e6 / io[si] / (1 + islip)       # 現物の1321の口数
    k = 3e6 - u * io[si] * (1 + islip)    # 現金（マイナスは借金）
    ux, cx = 0.0, 0.0                     # 信用の1321（口数・買値の合計）
    if mode == "bench" and lev > 1.0:
        ux = (lev - 1.0) * 3e6 / io[si]
        cx = ux * io[si] * (1 + islip)
    pos: dict[int, dict] = {}             # 信用の個別株
    last = np.full(c.shape[1], np.nan)
    pending: list[int] = []
    exit_next: set[int] = set()
    x_until, x_exit, x_pending = -1, False, False
    force = False
    calls = 0
    exposure = []
    trades = []
    eq = np.full(n, np.nan)

    def px_last(j: int, i: int) -> float:
        if math.isfinite(c[i, j]):
            last[j] = c[i, j]
        return last[j] if math.isfinite(last[j]) else pos[j]["entry"]

    def close_stock(j: int, px: float, i: int) -> None:
        nonlocal k
        p = pos.pop(j)
        proceeds = p["sh"] * px * (1 - slip)
        k += proceeds - p["cost"]
        trades.append({"ret": proceeds / p["cost"] - 1, "entry_i": p["i"], "exit_i": i})

    def close_index(px: float) -> None:
        nonlocal k, ux, cx
        k += ux * px * (1 - islip) - cx
        ux, cx = 0.0, 0.0

    def equity(i: int, px_idx: float) -> float:
        return u * px_idx + k + sum(p["sh"] * px_last(j, i) - p["cost"] for j, p in pos.items()) + ux * px_idx - cx

    for i in range(si, n):
        if i > si:
            days = (cal[i] - cal[i - 1]).days
            k -= (sum(p["cost"] for p in pos.values()) + cx + max(-k, 0.0)) * RATE * days / 365
            e_open = equity(i - 1, ic[i - 1])
            # 寄り：追証の決済 → 売り → 月初の戻し → 買い
            if force:
                for j in list(pos):
                    close_stock(j, float(o[i, j]) if math.isfinite(o[i, j]) and o[i, j] > 0 else px_last(j, i - 1), i)
                if ux:
                    close_index(io[i])
                pending, exit_next, x_pending, force = [], set(), False, False
            for j in list(exit_next):
                if j in pos:
                    close_stock(j, float(o[i, j]) if math.isfinite(o[i, j]) and o[i, j] > 0 else px_last(j, i - 1), i)
            exit_next.clear()
            if mode == "index" and x_exit and ux:
                close_index(io[i])
            x_exit = False
            new_month = cal[i].month != cal[i - 1].month
            if new_month:
                du = e_open / io[i] - u
                k -= du * io[i] + abs(du) * io[i] * islip
                u += du
                if mode == "bench":
                    if ux:
                        close_index(io[i])
                    if lev > 1.0:
                        ux = (lev - 1.0) * e_open / io[i]
                        cx = ux * io[i] * (1 + islip)
            if mode == "index" and x_pending and not ux:
                ux = pos_pct * e_open / io[i]
                cx = ux * io[i] * (1 + islip)
            x_pending = False
            if mode == "stock" and pending:
                for j in pending:
                    if len(pos) >= max_pos or j in pos:
                        continue
                    op = o[i, j]
                    if not (math.isfinite(op) and op > 0) or (h[i, j] > 0 and h[i, j] == l[i, j]):
                        continue
                    fill = float(op) * (1 + slip)
                    budget = e_open * pos_pct
                    t = tv[i - 1, j]
                    budget = min(budget, float(t) * 0.01 if math.isfinite(t) else 0.0)
                    sh = float(int(budget // fill))
                    if sh < 1:
                        continue
                    pos[j] = {"sh": sh, "entry": fill, "cost": sh * fill, "i": i}
                pending = []
        # 引け：個別株の売りの判定
        for j in list(pos):
            p = pos[j]
            age = i - p["i"]
            if not math.isfinite(c[i, j]):
                if age >= MAX_HOLD + 5:
                    close_stock(j, px_last(j, i), i)
                continue
            if age >= MAX_HOLD:
                close_stock(j, float(c[i, j]), i)
            elif exit_flag[i, j]:
                exit_next.add(j)
        e_close = equity(i, ic[i])
        eq[i] = e_close
        notional = sum(p["sh"] * px_last(j, i) for j, p in pos.items()) + ux * ic[i]
        exposure.append((u * ic[i] + notional) / e_close if e_close > 0 else np.nan)
        margin = sum(p["cost"] for p in pos.values()) + cx
        if margin > 0:
            unreal = sum(p["sh"] * px_last(j, i) - p["cost"] for j, p in pos.items()) + ux * ic[i] - cx
            if (HAIRCUT * u * ic[i] + k + unreal) / margin < MAINT:
                force = True
                calls += 1
                continue
        if i + 1 >= n or signal is None:
            continue
        if mode == "index":
            if signal[i]:
                x_until = i + MAX_HOLD
                x_pending = not ux
            elif ux and i >= x_until:
                x_exit = True
        elif mode == "stock" and signal[i]:
            free = max_pos - len(pos) + len(exit_next)
            if free > 0:
                cand = np.where(entries[i])[0]
                cand = cand[np.argsort(-np.nan_to_num(tv[i, cand], nan=-np.inf))]
                pending = [j for j in cand if j not in pos][:free]
    s = pd.Series(eq[si:], index=cal[si:])
    ex = np.array(exposure, dtype=float)
    info = {"margin_calls": calls, "avg_exposure": round(float(np.nanmean(ex)), 3), "max_exposure": round(float(np.nanmax(ex)), 3),
            "days_above_1x_pct": round(float(np.nanmean(ex > 1.001)) * 100, 1), "trades": len(trades)}
    if trades:
        r = np.array([t["ret"] for t in trades])
        info.update({"trade_mean_pct": round(float(r.mean()) * 100, 2), "trade_win_rate": round(float((r > 0).mean()), 3)})
    return s, info


def bench_curve(m, ib, si: int) -> dict[float, tuple[pd.Series, dict]]:
    return {round(L, 2): simulate(m, ib, si, mode="bench", lev=round(L, 2)) for L in np.arange(1.0, 3.0001, 0.05)}


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    ib = st.bench_arrays(m, ia.load_1321())
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / np.maximum(1, mask.sum(axis=1))
    benches = bench_curve(m, ib, si)
    bm = {L: {**ia.metrics(s, st.SPLIT), **info} for L, (s, info) in benches.items()}
    out = {"bench": bm}
    for name, (mode, thr, mp, pp) in VARIANTS.items():
        sig = share >= thr
        e = base["entries"] & sig[:, None]
        res = {"mode": mode, "threshold": thr, "max_pos": mp, "pos_pct": pp}
        for tag, sl, isl in (("1x", 0.0005, 0.0002), ("2x", 0.0010, 0.0004)):
            s, info = simulate(m, ib, si, mode=mode, signal=sig, entries=e, exit_flag=base["exit_flag"], max_pos=mp, pos_pct=pp,
                               slip=sl, islip=isl)
            res[tag] = {**ia.metrics(s, st.SPLIT), **info, "cagr_to_2025": v8.cagr_until(s, v8.CUT_2025)}
            if tag == "1x":
                res["monthly"] = iz.monthly_equity(s)
        dd = res["1x"]["max_dd_pct"]
        ok = [L for L, b in bm.items() if b["max_dd_pct"] >= dd]
        L = max(ok) if ok else 1.0
        res["matched_L"] = L
        res["matched_bench"] = {k: bm[L][k] for k in ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct", "max_dd_pct", "sharpe",
                                                      "margin_calls")}
        out[name] = res
        r, b = res["1x"], res["matched_bench"]
        v8.log(f"{name}@{uni}: 年利 {r['cagr_pct']}（{r['first_half_cagr_pct']}／{r['second_half_cagr_pct']}） 2x {res['2x']['cagr_pct']} "
               f"DD {r['max_dd_pct']} Sh {r['sharpe']} 追証 {r['margin_calls']} 平均倍率 {r['avg_exposure']}（最大 {r['max_exposure']}、"
               f"1倍超の日 {r['days_above_1x_pct']}%） 取引 {r['trades']} 平均 {r.get('trade_mean_pct')}% 勝率 {r.get('trade_win_rate')} | "
               f"同DDの1321×{L}: 年利 {b['cagr_pct']}（{b['first_half_cagr_pct']}／{b['second_half_cagr_pct']}） DD {b['max_dd_pct']} Sh {b['sharpe']}")
    b1 = bm[1.0]
    v8.log(f"1321×1.0@{uni}: 年利 {b1['cagr_pct']} DD {b1['max_dd_pct']} Sh {b1['sharpe']}  ×1.5: {bm[1.5]['cagr_pct']} DD {bm[1.5]['max_dd_pct']} "
           f"×2.0: {bm[2.0]['cagr_pct']} DD {bm[2.0]['max_dd_pct']} 追証 {bm[2.0]['margin_calls']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    keys = ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct")
    results, cand = {}, {}
    sh1 = None
    for f in sorted(OUT.glob("*.json")):
        data = json.loads(f.read_text())
        sh1 = data["bench"]["1.0"]["sharpe"]
        rows = []
        for name, r in data.items():
            if name == "bench":
                continue
            b = r["matched_bench"]
            g1 = all(r["1x"][k] > b[k] for k in keys) and r["2x"]["cagr_pct"] > b["cagr_pct"]
            g2 = r["1x"]["sharpe"] > sh1
            rows.append({"name": name, "beats_matched_1321": bool(g1), "beats_1321_sharpe": bool(g2), "matched_L": r["matched_L"],
                         "matched_bench": b, **{k: r["1x"][k] for k in ("cagr_pct", "first_half_cagr_pct", "second_half_cagr_pct", "max_dd_pct",
                                                                         "sharpe", "margin_calls", "avg_exposure", "max_exposure",
                                                                         "cagr_to_2025")},
                         "cagr_2x_pct": r["2x"]["cagr_pct"], "monthly": r["monthly"]})
            cand.setdefault(name, []).append(bool(g1 and g2))
        results[f.stem] = {"rows": rows, "bench": {L: {k: v for k, v in b.items() if k in ("cagr_pct", "max_dd_pct", "sharpe", "margin_calls")}
                                                   for L, b in data["bench"].items()}}
    fc = [k for k, v in cand.items() if all(v)]
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__, "results": results,
                                     "forward_candidates": fc}, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: forward candidates = {fc}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
