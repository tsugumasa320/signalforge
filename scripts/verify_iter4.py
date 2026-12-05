"""見直しループ4回目（2026-12-06、事前登録）：「強制的・遅れて売買する人」を狙う新しいアイデアと、日中データでの確認。

A. 決算後のドリフト（PEAD）：決算発表の翌営業日に大きく上がった（下がった）銘柄は、その後も同じ方向に動き続けるか。
   誰が払うか：決算を見てから少しずつ買う（売る）、反応の遅い投資家。日本では弱まったが、個人の持ち株が多い銘柄では残るという研究
   （Jinushi 2023, The Japanese Accounting Review）。
   基本形：上位1000、翌営業日の値動き（決算日の引け→翌営業日の引け）が+5%以上、その日の引けで買い、20営業日後の引けで売り。
   比較：−5%以下で空売り（上位1000）、保有5・10日、閾値+3%・+8%。決算日は data/alt/earnings（yfinance）。
B. 年末の損出し売り：12月に、年初から大きく下げた銘柄を、節税のために売る個人がいる。年内の受渡しに間に合う最終日の引けで、
   年初来の下落率が大きい10銘柄（上位1000）を買い、10営業日後（1月中旬）の引けで売る。
   誰が払うか：損失を確定するために値段を問わず売る人。米国の「1月効果」の研究と同じ仕組み。
C. 日中データ（1時間足、約1,000銘柄・2024年10月〜）：ストップ高の翌日、どの時間帯に下げているか（空売りの最適な時間）。

  uv run python scripts/verify_iter4.py --part A   （B, C も）
"""
from __future__ import annotations

import argparse
import json
import os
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
OUT = ROOT / "out" / "iter4"


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def evaluate(m, ent, hold, si, bn, bt, *, direction=1, close=True, borrow=0.0):
    res = {}
    for slip in (0.0005, 0.0010):
        tr, sret, cnt = st.run_signals(m, ent, None, hold, start_i=si, slippage=slip, entry_at_close=close,
                                       direction=direction, borrow=borrow)
        st.attach_bench(tr, *bn, "bret_n", daily=False)
        st.attach_bench(tr, *bt, "bret_t", daily=False)
        h = st.half_stats(tr, m.cal)
        curve, _ = st.pnl_curve(m, sret, cnt, si)
        res[str(slip)] = {"all": h["all"], "h1": h["h1"], "h2": h["h2"], "sharpe": ia.metrics(curve, st.SPLIT).get("sharpe")}
    return res


def capital(m, ent, hold, si, score):
    out = {}
    for slip in (0.0005, 0.0010):
        eq, tr = st.run_capital(m, ent, score, None, hold, start_i=si, slippage=slip, max_pos=10, pos_pct=0.10, lot=1,
                                entry_at_close=True, adv_cap=0.01)
        mt = ia.metrics(eq, st.SPLIT)
        out[str(slip)] = {**mt, **ia.trade_stats([t["pnl"] for t in tr])}
        if slip == 0.0005:
            out["monthly"] = iz.monthly_equity(eq)
    return out


def part_a(m, si, bn, bt):
    masks = st.universe_masks(m)
    mask = masks["U1000"]
    pos = {t: j for j, t in enumerate(m.tickers)}
    react = np.zeros(m.c.shape, dtype=bool)  # 決算翌営業日
    for f in (DATA / "alt" / "earnings").glob("*.json"):
        d = json.loads(f.read_text())
        j = pos.get(d.get("ticker"))
        if j is None:
            continue
        for day in d.get("event_dates", []):
            k = int(m.cal.searchsorted(pd.Timestamp(day), side="right"))  # 発表日の翌営業日
            if 0 < k < len(m.cal):
                react[k, j] = True
    with np.errstate(invalid="ignore", divide="ignore"):
        r1 = m.c / st.shift(m.c, 1) - 1
    g = ~st.glitch(m)
    out = {"events": int(react[si:].sum())}
    score = np.nan_to_num(m.tv, nan=0.0)
    for name, thr, hold, d in (("long5_20", 0.05, 20, 1), ("long5_10", 0.05, 10, 1), ("long5_5", 0.05, 5, 1),
                               ("long3_20", 0.03, 20, 1), ("long8_20", 0.08, 20, 1), ("short5_20", -0.05, 20, -1),
                               ("short5_5", -0.05, 5, -1)):
        ent = react & mask & g & (st._b(r1 >= thr) if d > 0 else st._b(r1 <= thr))
        out[name] = {"signal": evaluate(m, ent, hold, si, bn, bt, direction=d, borrow=st.BORROW if d < 0 else 0.0)}
        if d > 0:
            out[name]["capital"] = capital(m, ent, hold, si, score)
        a = out[name]["signal"]["0.0005"]["all"]
        log(f"A {name}: n={a.get('trades')} E={a.get('expectancy_pct')} PF={a.get('profit_factor')} exT={a.get('excess_topix_pct')}")
    return out


def tax_day_mask(m) -> np.ndarray:
    """年内受渡しの最終約定日（受渡しは2019年7月16日から T+2、それ以前は T+3）。"""
    out = np.zeros(len(m.cal), dtype=bool)
    years = sorted(set(m.cal.year))
    for y in years:
        days = m.cal[m.cal.year == y]
        if len(days) == 0 or days[-1].month != 12:
            continue
        lag = 2 if days[-1] >= pd.Timestamp("2019-07-16") else 3
        k = int(m.cal.get_loc(days[-1])) - lag
        out[k] = True
    return out


def part_b(m, si, bn, bt):
    masks = st.universe_masks(m)
    mask = masks["U1000"]
    tday = tax_day_mask(m)
    ent = np.zeros(m.c.shape, dtype=bool)
    detail = []
    for k in np.where(tday)[0]:
        y = m.cal[k].year
        first = int(np.where(m.cal.year == y)[0][0])
        with np.errstate(invalid="ignore", divide="ignore"):
            ytd = m.c[k] / m.c[first] - 1
        row = np.where(mask[k] & ~st.glitch(m)[k] & np.isfinite(ytd), ytd, np.inf)
        idx = np.argsort(row)[:10]
        idx = idx[np.isfinite(row[idx])]
        ent[k, idx] = True
        detail.append({"date": str(m.cal[k].date()), "worst_ytd_pct": [round(float(row[i]) * 100, 1) for i in idx]})
    out = {"days": detail}
    for hold in (5, 10, 15):
        out[f"hold{hold}"] = evaluate(m, ent, hold, si, bn, bt)
        a = out[f"hold{hold}"]["0.0005"]["all"]
        log(f"B hold{hold}: n={a.get('trades')} E={a.get('expectancy_pct')} PF={a.get('profit_factor')} exT={a.get('excess_topix_pct')}")
    # 年ごとの平均（10銘柄の平均損益）
    tr, _, _ = st.run_signals(m, ent, None, 10, start_i=si, slippage=0.0005, entry_at_close=True)
    by = {}
    for t in tr:
        by.setdefault(str(m.cal[t["entry_i"]].year), []).append(t["ret"])
    out["by_year_hold10"] = {y: round(float(np.mean(v)) * 100, 2) for y, v in sorted(by.items())}
    return out


def part_c(m):
    masks = st.universe_masks(m)
    mask = masks["U1000"]
    lu = st.limit_up_close(m) & mask & ~st.glitch(m)
    rows = []
    for j, t in enumerate(m.tickers):
        days = np.where(lu[:, j])[0]
        if not len(days):
            continue
        p = DATA / f"{t}_1h.pkl"
        if not p.exists():
            continue
        f = pd.read_pickle(p)
        if f.index.tz is not None:
            f.index = f.index.tz_convert("Asia/Tokyo").tz_localize(None)
        for k in days:
            if k + 1 >= len(m.cal):
                continue
            nd = m.cal[k + 1]
            bars = f[f.index.normalize() == nd]
            if len(bars) < 4:
                continue
            o = float(m.o[k + 1, j])  # 日足の寄り値（調整後）を、1時間足の始値で比率にする
            ob = float(bars["open"].iloc[0])
            if not (o > 0 and ob > 0):
                continue
            rel = {f"{ts.hour:02d}:{ts.minute:02d}": float(v) / ob - 1 for ts, v in bars["close"].items()}
            rows.append({"date": str(nd.date()), "ticker": t, "path": rel, "close": float(bars["close"].iloc[-1]) / ob - 1})
    out = {"events": len(rows)}
    if rows:
        keys = sorted({k for r in rows for k in r["path"]})
        out["avg_path_from_open"] = {k: round(float(np.mean([r["path"][k] for r in rows if k in r["path"]])) * 100, 3) for k in keys}
        # 各時刻に空売りして引けで買い戻した場合の平均損益（コスト前）
        out["short_from_time_to_close"] = {k: round(float(np.mean([-(1 + r["close"]) / (1 + r["path"][k]) + 1 for r in rows if k in r["path"]])) * 100, 3)
                                           for k in keys}
    log(f"C events {out['events']}")
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--part", choices=("A", "B", "C"), required=True)
    a = ap.parse_args()
    m = vst.load()
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bn = st.bench_arrays(m, ia.load_1321())
    bt = st.bench_arrays(m, ia.load_topix())
    res = {"A": lambda: part_a(m, si, bn, bt), "B": lambda: part_b(m, si, bn, bt), "C": lambda: part_c(m)}[a.part]()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{a.part}.json").write_text(json.dumps(res, default=ia._json_default))


if __name__ == "__main__":
    main()
