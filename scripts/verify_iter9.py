"""見直しループ9回目（2026-12-06、事前登録）：個人投資家コミュニティ発のアノマリー（調査レポート）を検証する。

1. 日中下落の反転買い：寄り→引けの値動きが対象（上位1000）の中で下位10%の銘柄を引けで買い、5営業日後の引けで売る（基本形）。
   比較：保有1・10・20日、上位10%（日中に上げた銘柄）。誰が払うか：寄りで飛びつき、日中に投げる個人（E1・E4 の買い版）。
2. 優待先回り：株主優待の権利付き最終日の60営業日前の引けで買い、前日の引けで売る（比較：40日前・20日前）。
   誰が払うか：権利日の直前に価格を気にせず買う優待取りの個人。※ 優待一覧は現在のもの（廃止された銘柄が抜けているので有利に偏る）。
3. 年末の損出し売りの反動（改良）：年初来−30%以下の銘柄（小型＝1001位以下・上位1000）を年内受渡しの最終日の引けで買い、7営業日後の引けで売る。
4. ストップ高の形での空売りの違い（E1）：翌日寄りで売り・引けで買い戻し。①終日張り付き（安値も制限値幅の上限）②引けでストップ高（張り付き以外）
   ③場中にストップ高に触れて剥がれた。上位1000・上位300。
5. 出来高を伴う投げの反発：−5%以下で引け、出来高が20日平均の2〜5倍の銘柄を引けで買い、5日後の引けで売る（比較：出来高の条件なし）。上位1000。
6. 新高値ブレイク（パラメータを減らした順張り）：終値が過去250日の高値を超えた日の引けで買い、−10%で損切り、20日安値割れで手仕舞い（最長120日）。
資金ありは、資産の10%ずつ・最大10銘柄・1株単位・空き資金は現金・候補が多い日は売買代金順・引け買い。

  uv run python scripts/verify_iter9.py --part 1   （2〜6）
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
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

DATA = Path(os.environ.get("SIGNALFORGE_DATA_DIR", ROOT / "data"))
OUT = ROOT / "out" / "iter9"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


class Ctx:
    def __init__(self) -> None:
        self.m = vst.load()
        self.masks = st.universe_masks(self.m)
        self.si = int(np.searchsorted(self.m.cal.values, np.datetime64(st.START)))
        self.bn = st.bench_arrays(self.m, ia.load_1321())
        self.bt = st.bench_arrays(self.m, ia.load_topix())
        self.score = np.nan_to_num(self.m.tv, nan=0.0)
        self.g = ~st.glitch(self.m)


def s1(cx: Ctx, ent, hold, *, exit_flag=None, stop=None, close=True, direction=1, borrow=0.0) -> dict:
    out = {}
    for slip in (0.0005, 0.0010):
        tr, sret, cnt = st.run_signals(cx.m, ent, exit_flag, hold, start_i=cx.si, slippage=slip, stop=stop, entry_at_close=close,
                                       direction=direction, borrow=borrow)
        st.attach_bench(tr, *cx.bn, "bret_n", daily=False)
        st.attach_bench(tr, *cx.bt, "bret_t", daily=False)
        h = st.half_stats(tr, cx.m.cal)
        curve, _ = st.pnl_curve(cx.m, sret, cnt, cx.si)
        out[str(slip)] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": ia.metrics(curve, st.SPLIT).get("sharpe")}
    return out


def s2(cx: Ctx, ent, hold, *, exit_flag=None, stop=None) -> dict:
    out = {}
    for slip in (0.0005, 0.0010):
        eq, tr = st.run_capital(cx.m, ent, cx.score, exit_flag, hold, start_i=cx.si, slippage=slip, stop=stop, max_pos=10,
                                pos_pct=0.10, lot=1, entry_at_close=True, adv_cap=0.01)
        out[str(slip)] = {**ia.metrics(eq, st.SPLIT), **ia.trade_stats([t["pnl"] for t in tr])}
        if slip == 0.0005:
            out["monthly"] = iz.monthly_equity(eq)
    return out


def show(name, r1, r2=None):
    a = r1["0.0005"]
    msg = (f"{name}: n={a['all'].get('trades')} E={a['all'].get('expectancy_pct')} PF={a['all'].get('profit_factor')} "
           f"H1={a['h1'].get('expectancy_pct')} H2={a['h2'].get('expectancy_pct')} E2x={r1['0.001']['all'].get('expectancy_pct')} "
           f"exT={a['all'].get('excess_topix_pct')}")
    if r2:
        c = r2["0.0005"]
        msg += f" | 年利 {c['cagr_pct']}（{c['first_half_cagr_pct']}／{c['second_half_cagr_pct']}） 2x {r2['0.001']['cagr_pct']} DD {c['max_dd_pct']} Sh {c['sharpe']}"
    log(msg)


def part1(cx: Ctx) -> dict:
    m = cx.m
    mask = cx.masks["U1000"] & cx.g
    with np.errstate(invalid="ignore", divide="ignore"):
        intra = np.where(mask & st._b(m.h > m.l), m.c / m.o - 1, np.nan)
    lo = np.nanquantile(intra, 0.10, axis=1)
    hi = np.nanquantile(intra, 0.90, axis=1)
    bottom = st._b(intra <= lo[:, None])
    top = st._b(intra >= hi[:, None])
    out = {}
    for name, ent, hold in (("日中下位10%・5日", bottom, 5), ("日中下位10%・1日", bottom, 1), ("日中下位10%・10日", bottom, 10),
                            ("日中下位10%・20日", bottom, 20), ("日中上位10%・5日（比較）", top, 5)):
        r1 = s1(cx, ent, hold)
        r2 = s2(cx, ent, hold) if "上位" not in name else None
        out[name] = {"s1": r1, "s2": r2}
        show(name, r1, r2)
    return out


def ex_rights_days(cal: pd.DatetimeIndex, months: list[int]) -> list[int]:
    """権利付き最終日（月末が基準日として）の位置。受渡しは2019年7月16日から T+2、それ以前は T+3。"""
    out = []
    for y in sorted(set(cal.year)):
        for mo in months:
            days = cal[(cal.year == y) & (cal.month == mo)]
            if len(days) == 0:
                continue
            last = days[-1]
            nxt = cal[cal > last]
            if len(nxt) == 0:
                continue
            lag = 2 if last >= pd.Timestamp("2019-07-16") else 3
            out.append(int(cal.get_loc(last)) - lag + 1)
    return out


def part2(cx: Ctx) -> dict:
    m = cx.m
    pos = {t.split(".")[0]: j for j, t in enumerate(m.tickers)}
    with open(DATA / "alt" / "yutai" / "yutai-list.csv", encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    out = {"companies": len(rows)}
    ent = {k: np.zeros(m.c.shape, dtype=bool) for k in (60, 40, 20)}
    used = 0
    for r in rows:
        j = pos.get(r["コード"].strip())
        if j is None or "末" not in (r.get("基準日") or ""):
            continue
        months = [int(x) for x in re.findall(r"(\d+)月", r.get("権利確定月") or "")]
        if not months:
            continue
        used += 1
        for k_last in ex_rights_days(m.cal, months):
            for b, arr in ent.items():
                i = k_last - b
                if i > cx.si and cx.masks["Uall"][i, j]:
                    arr[i, j] = True
    out["used"] = used
    for b in (60, 40, 20):
        r1 = s1(cx, ent[b] & cx.g, b - 1)
        r2 = s2(cx, ent[b] & cx.g, b - 1)
        out[f"{b}営業日前に買い・前日に売り"] = {"s1": r1, "s2": r2}
        show(f"優待 {b}日前→前日", r1, r2)
    return out


def part3(cx: Ctx) -> dict:
    m = cx.m
    tday = np.zeros(len(m.cal), dtype=bool)
    for y in sorted(set(m.cal.year)):
        days = m.cal[m.cal.year == y]
        if len(days) and days[-1].month == 12:
            lag = 2 if days[-1] >= pd.Timestamp("2019-07-16") else 3
            tday[int(m.cal.get_loc(days[-1])) - lag] = True
    out = {}
    for uni in ("Usmall", "U1000"):
        ent = np.zeros(m.c.shape, dtype=bool)
        for k in np.where(tday)[0]:
            first = int(np.where(m.cal.year == m.cal[k].year)[0][0])
            with np.errstate(invalid="ignore", divide="ignore"):
                ytd = m.c[k] / m.c[first] - 1
            ent[k] = cx.masks[uni][k] & cx.g[k] & st._b(ytd <= -0.30)
        r1 = s1(cx, ent, 7)
        out[uni] = {"s1": r1}
        show(f"損出し反動 {uni}", r1)
    return out


def part4(cx: Ctx) -> dict:
    m = cx.m
    with np.errstate(invalid="ignore", divide="ignore"):
        base = st.shift(m.c, 1) * m.rf
        up = base + st.limit_width(base)
        rh, rl, rc = m.h * m.rf, m.l * m.rf, m.c * m.rf
        hit = rh >= up * 0.999
        stick = st._b(hit & (rl >= up * 0.999))
        close_lu = st._b(hit & (rc >= up * 0.999)) & ~stick
        touch = st._b(hit & (rc < up * 0.999))
    out = {}
    for uni in ("U1000", "U300"):
        mk = cx.masks[uni] & cx.g
        for name, sig in (("終日張り付き", stick), ("引けでストップ高（張り付き以外）", close_lu), ("場中に触れて剥がれた", touch)):
            res = {}
            for slip in (0.0005, 0.0010):
                tr, _, _ = st.run_next_day_intraday(m, sig & mk, start_i=cx.si, slippage=slip)
                h = st.half_stats(tr, m.cal)
                res[str(slip)] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": None}
            out[f"{name}@{uni}"] = res
            show(f"空売り {name}@{uni}", res)
    return out


def part5(cx: Ctx) -> dict:
    m = cx.m
    mk = cx.masks["U1000"] & cx.g
    with np.errstate(invalid="ignore", divide="ignore"):
        r1 = m.c / st.shift(m.c, 1) - 1
        vr = m.v / st.shift(st.roll(m.v, 20), 1)
    down = st._b(r1 <= -0.05) & mk
    out = {}
    for name, ent in (("−5%以下・出来高2〜5倍", down & st._b((vr >= 2) & (vr <= 5))), ("−5%以下（出来高の条件なし）", down),
                      ("−5%以下・出来高5倍超", down & st._b(vr > 5))):
        a = s1(cx, ent, 5)
        b = s2(cx, ent, 5)
        out[name] = {"s1": a, "s2": b}
        show(name, a, b)
    return out


def part6(cx: Ctx) -> dict:
    m = cx.m
    out = {}
    with np.errstate(invalid="ignore", divide="ignore"):
        hi250 = st.shift(st.roll(m.h, 250, "max", minp=250), 1)
        lo20 = st.shift(st.roll(m.l, 20, "min"), 1)
    brk = st._b(m.c > hi250)
    xf = st._b(m.c < lo20)
    for uni in ("U300", "U1000"):
        ent = brk & cx.masks[uni] & cx.g
        a = s1(cx, ent, 120, exit_flag=xf, stop=0.10)
        b = s2(cx, ent, 120, exit_flag=xf, stop=0.10)
        out[uni] = {"s1": a, "s2": b}
        show(f"新高値ブレイク {uni}", a, b)
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", type=int, required=True)
    a = ap.parse_args()
    cx = Ctx()
    res = {1: part1, 2: part2, 3: part3, 4: part4, 5: part5, 6: part6}[a.part](cx)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"part{a.part}.json").write_text(json.dumps(res, default=ia._json_default, ensure_ascii=False))


if __name__ == "__main__":
    main()
