"""曜日ごとの値動きの癖（2026-12-06）。「金曜は週末に持ち越したくない人の売りで下がる」などを確かめる。

対象：TOPIX ETF（1306）・日経225 ETF（1321）と、個別株（上位300・上位1000の等金額平均）。期間は2016年12月〜。
曜日ごとに、次の3つの平均とt値（平均÷標準誤差）を出す。前半（〜2020年）・後半（2021年〜）にも分ける。
  - 1日（前日の引け→その日の引け）
  - 夜間（前日の引け→その日の寄り）。月曜の夜間＝金曜の引け→月曜の寄り（週末をまたぐ）
  - 日中（その日の寄り→引け）
連休明け（前の営業日から3日以上空いた日、月曜を除く）も別に出す。

  uv run python scripts/verify_weekday.py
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

import verify_signal_test as vst

from signalforge.research import index_anomalies as ia
from signalforge.research import signal_test as st

PUBLISHED = ROOT / "data" / "published" / "weekday_verification.json"
DAYS = ["月", "火", "水", "木", "金"]


def log(msg: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {msg}", flush=True)


def stats(x: pd.Series) -> dict:
    x = x.dropna()
    if len(x) < 20:
        return {"n": len(x)}
    se = x.std() / np.sqrt(len(x))
    return {"n": len(x), "mean_pct": round(float(x.mean()) * 100, 4), "t": round(float(x.mean() / se), 2) if se > 0 else None,
            "up_share": round(float((x > 0).mean()), 3)}


def table(df: pd.DataFrame) -> dict:
    """df: index=日付, 列 day/night/intra（リターン）。"""
    out = {}
    gap = pd.Series(df.index, index=df.index).diff().dt.days
    for period, sel in (("all", df.index >= st.START), ("h1", (df.index >= st.START) & (df.index < st.SPLIT)),
                        ("h2", df.index >= st.SPLIT)):
        d = df[sel]
        g = gap[sel]
        res = {}
        for k, name in enumerate(DAYS):
            w = d[d.index.dayofweek == k]
            res[name] = {c: stats(w[c]) for c in ("day", "night", "intra")}
        hol = d[(g >= 3) & (d.index.dayofweek != 0)]
        res["連休明け（月曜以外）"] = {c: stats(hol[c]) for c in ("day", "night", "intra")}
        out[period] = res
    return out


def etf_frame(df: pd.DataFrame) -> pd.DataFrame:
    df = df[df.index >= pd.Timestamp("2016-06-01")]
    return pd.DataFrame({"day": df["close"].pct_change(), "night": df["open"] / df["close"].shift(1) - 1,
                         "intra": df["close"] / df["open"] - 1}, index=df.index)


def main() -> None:
    res = {"doc": __doc__, "generated_at": datetime.now(UTC).isoformat(timespec="seconds")}
    res["TOPIX(1306)"] = table(etf_frame(ia.load_topix()))
    res["日経225(1321)"] = table(etf_frame(ia.load_1321()))
    m = vst.load()
    masks = st.universe_masks(m)
    with np.errstate(invalid="ignore", divide="ignore"):
        day = m.c / st.shift(m.c, 1) - 1
        night = m.o / st.shift(m.c, 1) - 1
        intra = m.c / m.o - 1
    bad = st.glitch(m) | ~np.isfinite(day) | (np.abs(day) > 0.4)
    for uni in ("U300", "U1000"):
        mk = masks[uni] & ~bad
        def avg(x, mk=mk):
            return pd.Series(np.nanmean(np.where(mk, x, np.nan), axis=1), index=m.cal)
        df = pd.DataFrame({"day": avg(day), "night": avg(night), "intra": avg(intra)})
        res[f"個別株（{uni}・等金額平均）"] = table(df)
        log(f"{uni} done")
    PUBLISHED.write_text(json.dumps(res, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    for k, v in res.items():
        if isinstance(v, dict) and "all" in v:
            print("==", k)
            for name, r in v["all"].items():
                print(f"  {name:12s} " + "  ".join(f"{c}:{r[c].get('mean_pct', 0):+.3f}%(t={r[c].get('t')},n={r[c]['n']})" for c in ("day", "night", "intra")))


if __name__ == "__main__":
    main()
