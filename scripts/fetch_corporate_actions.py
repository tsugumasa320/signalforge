#!/usr/bin/env python3
"""Yahoo Finance から株式分割・併合と配当の履歴を取得し、data/universe/corporate_actions.json に保存する（2026-12-05 追加）。

研究用の日足（data/*.T_1d.pkl）は分割調整後の株価なので、この履歴を使って「当時実際に取引されていた株価」に戻す
（100株で買えるか・株価○円以下・低位株・値幅制限の判定に使う）。

  uv run python scripts/fetch_corporate_actions.py            # data/*.T_1d.pkl の全銘柄
  uv run python scripts/fetch_corporate_actions.py --limit 50 # 試しに50銘柄

ネットにつながる手元のPCで実行する（数分〜十数分）。途中で止めても、取得済みの銘柄は残り、次回は続きから取得する。
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path

import pandas as pd
import yfinance as yf

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("SIGNALFORGE_DATA_DIR", ROOT / "data"))
OUT = DATA / "universe" / "corporate_actions.json"
START = "2012-01-01"
BATCH = 60
# 配当調整の有無を確かめるため、何銘柄かは配当未調整の終値も保存する
PROBE = ("7203.T", "8306.T", "9432.T", "6758.T", "8058.T")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()
    tickers = sorted(p.name.split("_")[0] for p in DATA.glob("*.T_1d.pkl"))
    if a.limit:
        tickers = tickers[: a.limit]
    doc = json.loads(OUT.read_text()) if OUT.exists() else {"source": "yfinance", "start": START, "tickers": {}, "probe_close": {}}
    todo = [t for t in tickers if t not in doc["tickers"]]
    print(f"{len(tickers)} 銘柄のうち未取得 {len(todo)}", flush=True)
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        try:
            data = yf.download(batch, start=START, interval="1d", auto_adjust=False, actions=True,
                               group_by="ticker", threads=8, progress=False, timeout=30)
        except Exception as exc:  # noqa: BLE001 - ネットワーク等。次回に続きから取る
            print("取得失敗", type(exc).__name__, exc, flush=True)
            time.sleep(5)
            continue
        for t in batch:
            try:
                d = data[t] if isinstance(data.columns, pd.MultiIndex) else data
            except KeyError:
                continue
            d = d.dropna(how="all")
            if d.empty:
                doc["tickers"][t] = {"splits": [], "dividends": [], "empty": True}
                continue
            idx = pd.to_datetime(d.index).tz_localize(None).strftime("%Y-%m-%d")
            sp = d.get("Stock Splits", pd.Series(0, index=d.index)).fillna(0).to_numpy()
            dv = d.get("Dividends", pd.Series(0, index=d.index)).fillna(0).to_numpy()
            doc["tickers"][t] = {"splits": [[idx[k], float(sp[k])] for k in range(len(idx)) if sp[k] not in (0, 1)],
                                 "dividends": [[idx[k], float(dv[k])] for k in range(len(idx)) if dv[k] != 0],
                                 "first": idx[0], "last": idx[-1]}
            if t in PROBE:
                doc["probe_close"][t] = {idx[k]: round(float(d["Close"].iloc[k]), 2) for k in range(0, len(idx), 20)}
        doc["fetched_at"] = datetime.now(UTC).isoformat(timespec="seconds")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(doc, ensure_ascii=False))
        print(f"{min(i + BATCH, len(todo))}/{len(todo)}", flush=True)
    n_split = sum(1 for v in doc["tickers"].values() if v.get("splits"))
    print(f"保存しました: {OUT}（{len(doc['tickers'])} 銘柄、分割・併合あり {n_split} 銘柄）")


if __name__ == "__main__":
    main()
