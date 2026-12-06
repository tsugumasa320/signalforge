"""見直しループ14回目（2026-12-06、事前登録・ユーザーの判断）：銘柄の選び方を「同じ日の候補の中での比較」で比べ直す。

11〜13回目は資金ありで実際に買った取引（100〜240回）で比べたが、投げ売りの日は数日ずつ固まって起きるため、差を見分けられなかった（L25）。
ここでは、投げ売りの日（BNF シグナルが対象の3%以上の日）の**すべての候補**について、そのシグナルを買った場合の結果を計算し、
同じ日の候補の中で、各ルールの上位の銘柄が、その日の候補全体の平均よりどれだけ良かったかを見る。
資金の制約を外すので件数が多い（上位300で約3,100件、上位1000で約10,300件）。

1件ごとの結果：シグナルの翌日寄りで買い（片道0.05%）、終値が25日線以上になった翌日寄りで売る（片道0.05%）、買ってから10営業日目は引けで売る。
期間 2016-12-01〜。前半〜2020-12-31、後半2021-01-01〜。

比べるルール（11・13回目と同じ定義。数字は変えない）：
  V0 売買代金（20日平均）が多い順
  DEEP 25日線乖離が深い順（見直しループ2回目の「深い順」）
  U1 直近5日のリターン − 同じ業種の平均 が小さい順（業種内で相対的に深く売られた順）
  U2 個別ニュースの代理に当たらない銘柄を先に（直近20日に、市場の中央値が−1%より上の日に−8%以下の下げがない）、同じなら売買代金順
  U3 財務難の代理に当たらない銘柄を先に（株価200円以上・250日騰落率−60%超・60日の値動きが上位5%でない）、同じなら売買代金順
  A1 下げのうち市場（β×TOPIX、10日）で説明できる割合が大きい順
  B1 シグナル日の出来高が前日までの20日平均の3倍以上を先に、同じなら売買代金順
  B2 引けの位置（(終値−安値)÷(高値−安値)）が高い順
  B3 25日前の終値 ÷ その時点の250日高値 が大きい順

指標（日ごとに計算し、日の固まり＝「場面」ごとに平均してから全場面で平均。場面は、前の投げ売りの日から10営業日以内に続く日をひとまとめにする）：
  上位5の超過：その日の順位の上位5件の平均 − その日の候補全体の平均（候補が6件以上の日だけ）
  上位10の超過：同じく上位10件（候補が11件以上の日だけ）
  順位相関：その日の順位と結果の順位の相関（スピアマン、候補が5件以上の日）
  t値：場面ごとの値の平均 ÷（標準偏差÷√場面数）
判定（結果を見る前に固定）：「上位5の超過」がプラスで t値≥2.0、かつ前半・後半ともプラス、を上位300と上位1000の両方で満たしたら「選ぶ力がある」。
  9ルール×2対象を同時に見るので、t値2.0は偶然でも1つ2つは超えうる（参考に、同じ日の中で順位をでたらめに入れ替えた1000回と比べたp値も出す）。
試行数：9ルール×2対象＝18。

  uv run python scripts/verify_bnf11.py --universe U300
  uv run python scripts/verify_bnf11.py --universe U1000
  uv run python scripts/verify_bnf11.py --merge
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

from signalforge.research import index_anomalies as ia
from signalforge.research import signal_test as st

OUT = ROOT / "out" / "bnf11"
PUBLISHED = ROOT / "data" / "published" / "bnf11_verification.json"
SLIP = 0.0005


def candidate_returns(m, e0: np.ndarray, exit_flag: np.ndarray, si: int) -> list[tuple[int, int, float]]:
    """(シグナル日, 銘柄, 結果) をすべての候補について。"""
    o, h, l, c = m.o, m.h, m.l, m.c
    n = len(m.cal)
    out = []
    for t, j in zip(*np.where(e0[si:])):
        t += si
        e = t + 1
        if e >= n:
            continue
        op = o[e, j]
        if not (np.isfinite(op) and op > 0) or (h[e, j] > 0 and h[e, j] == l[e, j]):
            continue
        entry = op * (1 + SLIP)
        px = None
        for d in range(e, min(n, e + 11)):
            if d - e >= 10:
                px = c[d, j]
                break
            if exit_flag[d, j] and d + 1 < n:
                px = o[d + 1, j]
                break
        if px is None or not np.isfinite(px):
            continue
        out.append((int(t), int(j), float(px * (1 - SLIP) / entry - 1)))
    return out


def episodes(days: list[int], gap: int = 10) -> dict[int, int]:
    ep, cur, last = {}, -1, -10_000
    for d in sorted(days):
        if d - last > gap:
            cur += 1
        ep[d] = cur
        last = d
    return ep


def evaluate(cands: pd.DataFrame, cal: pd.DatetimeIndex) -> dict:
    ep = episodes(cands["t"].unique().tolist())
    res = {}
    for half, sel in (("all", slice(None)), ("h1", cands["t"].map(lambda t: cal[t] < st.SPLIT)), ("h2", cands["t"].map(lambda t: cal[t] >= st.SPLIT))):
        df = cands if half == "all" else cands[sel]
        rows = []
        for t, g in df.groupby("t"):
            g = g.sort_values("score", ascending=False)
            avg = g["ret"].mean()
            r = {"t": t, "ep": ep[t], "n": len(g)}
            r["top5"] = g["ret"].iloc[:5].mean() - avg if len(g) > 5 else np.nan
            r["top10"] = g["ret"].iloc[:10].mean() - avg if len(g) > 10 else np.nan
            r["ic"] = g["score"].rank().corr(g["ret"].rank()) if len(g) >= 5 and g["score"].nunique() > 1 else np.nan
            rows.append(r)
        d = pd.DataFrame(rows)
        out = {"days": int(len(d)), "episodes": int(d["ep"].nunique()) if len(d) else 0}
        for k in ("top5", "top10", "ic"):
            e = d.groupby("ep")[k].mean().dropna()
            mu = float(e.mean()) if len(e) else np.nan
            se = float(e.std(ddof=1) / np.sqrt(len(e))) if len(e) > 1 else np.nan
            scale = 100 if k != "ic" else 1
            out[k] = round(mu * scale, 3) if np.isfinite(mu) else None
            out[f"{k}_t"] = round(mu / se, 2) if se and np.isfinite(se) and se > 0 else None
            out[f"{k}_episodes"] = int(len(e))
        res[half] = out
    return res


def perm_p(cands: pd.DataFrame, n_perm: int = 1000, seed: int = 0) -> float | None:
    """同じ日の中で順位をでたらめに入れ替えたとき、上位5の超過（場面平均の平均）が実際以上になる割合。"""
    ep = episodes(cands["t"].unique().tolist())
    days = [(ep[t], g["ret"].to_numpy(), g["score"].to_numpy()) for t, g in cands.groupby("t") if len(g) > 5]
    if not days:
        return None
    def stat(order_fn):
        per_ep: dict[int, list[float]] = {}
        for e, r, sc in days:
            idx = order_fn(r, sc)
            per_ep.setdefault(e, []).append(r[idx[:5]].mean() - r.mean())
        return float(np.mean([np.mean(v) for v in per_ep.values()]))
    obs = stat(lambda r, sc: np.argsort(-sc, kind="stable"))
    rng = np.random.default_rng(seed)
    hits = sum(stat(lambda r, sc: rng.permutation(len(r))) >= obs for _ in range(n_perm))
    return round((hits + 1) / (n_perm + 1), 4)


def rule_scores(m, mask: np.ndarray, bt, tv: np.ndarray) -> dict[str, np.ndarray]:
    """14回目の9ルールの点数（大きいほど先に買う）。"""
    tv_tie = tv / (tv.max() + 1.0)
    with np.errstate(invalid="ignore", divide="ignore"):
        c, h, l, v = m.c, m.h, m.l, m.v
        r1 = c / st.shift(c, 1) - 1
        r5 = c / st.shift(c, 5) - 1
        r250 = c / st.shift(c, 250) - 1
        sd60 = st.roll(r1, 60, "std")
        med = np.nanmedian(np.where(mask, r1, np.nan), axis=1)
        sd_rank = pd.DataFrame(np.where(mask, sd60, np.nan)).rank(axis=1, pct=True).to_numpy()
        distress = st._b(c * m.rf < 200) | st._b(r250 <= -0.60) | st._b(sd_rank >= 0.95)
        news_ex = v8.rolling_any(st._b(r1 <= -0.08) & (med > -0.01)[:, None], 20)
        kairi = c / st.roll(c, 25) - 1
        # 業種
        sectors = {r["ticker"]: r.get("sector_tse", "") for r in json.loads((ROOT / "config/forward/universe.json").read_text())["stocks"]}
        names = sorted({s for s in sectors.values() if s})
        sec_id = np.array([names.index(sectors[t]) if sectors.get(t) in names else -1 for t in m.tickers])
        sec_r5 = np.full(c.shape, np.nan)
        for s in range(len(names)):
            idx = np.where(sec_id == s)[0]
            if len(idx):
                sec_r5[:, idx] = np.nanmean(np.where(mask[:, idx], r5[:, idx], np.nan), axis=1)[:, None]
        rel5 = r5 - np.where(np.isfinite(sec_r5), sec_r5, r5)
        # A1
        tp = bt[1]
        trt = np.r_[np.nan, tp[1:] / tp[:-1] - 1]
        ts = pd.Series(trt)
        tmean = ts.rolling(250, min_periods=120).mean().to_numpy()
        tvar = ts.rolling(250, min_periods=120).var(ddof=0).to_numpy()
        cov = st.roll(r1 * trt[:, None], 250, minp=120) - st.roll(r1, 250, minp=120) * tmean[:, None]
        beta = np.clip(cov / tvar[:, None], 0, 3)
        t10 = tp / np.r_[np.full(10, np.nan), tp[:-10]] - 1
        s10 = c / st.shift(c, 10) - 1
        expl = np.clip(np.nan_to_num(np.where((t10[:, None] < 0) & (s10 < 0), beta * t10[:, None] / s10, 0.0), nan=0.0), 0, 1.5)
        climax = np.nan_to_num(v / st.shift(st.roll(v, 20), 1) >= 3.0, nan=0).astype(bool)
        rng = h - l
        clv = np.nan_to_num(np.where(rng > 0, (c - l) / rng, 0.5), nan=0.5)
        near_high = np.nan_to_num(st.shift(c / st.roll(h, 250, "max", minp=120), 25), nan=0.0)
    return {
        "V0 売買代金順": tv,
        "DEEP 乖離が深い順": np.nan_to_num(-kairi, nan=-9),
        "U1 業種内の相対下落順": np.nan_to_num(-rel5, nan=-9),
        "U2 個別ニュース代理なしを先に": (~news_ex) * 10 + tv_tie,
        "U3 財務難代理なしを先に": (~distress) * 10 + tv_tie,
        "A1 市場で説明できる割合が大きい順": expl,
        "B1 セリングクライマックスを先に": climax * 10 + tv_tie,
        "B2 引けの位置が高い順": clv,
        "B3 下げる前に52週高値に近かった順": near_high,
    }


def run(uni: str) -> None:
    m = vst.load()
    masks = st.universe_masks(m)
    mask = masks[uni]
    ctx = {"liquid": masks["Uliq"]}
    del masks
    si = int(np.searchsorted(m.cal.values, np.datetime64(st.START)))
    bt = st.bench_arrays(m, ia.load_topix())
    nmem = np.maximum(1, mask.sum(axis=1))
    tv = np.nan_to_num(m.tv, nan=0.0)
    scores = rule_scores(m, mask, bt, tv)
    base = st.entry_spec("BNF", m, mask, ctx)
    share = base["entries"].sum(axis=1) / nmem
    e0 = base["entries"] & (share >= 0.03)[:, None]
    cands = candidate_returns(m, e0, base["exit_flag"], si)
    tt = np.array([x[0] for x in cands])
    jj = np.array([x[1] for x in cands])
    rr = np.array([x[2] for x in cands])
    v8.log(f"候補 {len(cands)} 件（{len(set(tt.tolist()))} 日）@{uni}、平均 {rr.mean() * 100:.2f}%、勝率 {(rr > 0).mean():.3f}")
    out = {"_info": {"candidates": len(cands), "days": len(set(tt.tolist())), "mean_ret_pct": round(float(rr.mean()) * 100, 3),
                     "win_rate": round(float((rr > 0).mean()), 3)}}
    for name, s in scores.items():
        df = pd.DataFrame({"t": tt, "j": jj, "ret": rr, "score": s[tt, jj].astype(float)})
        res = evaluate(df, m.cal)
        res["perm_p_top5"] = perm_p(df)
        out[name] = res
        a = res["all"]
        v8.log(f"{name}@{uni}: 上位5の超過 {a['top5']}%（t={a['top5_t']}、前半 {res['h1']['top5']}／後半 {res['h2']['top5']}） "
               f"上位10 {a['top10']}%（t={a['top10_t']}） 順位相関 {a['ic']}（t={a['ic_t']}） 場面 {a['top5_episodes']} 入れ替えp {res['perm_p_top5']}")
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{uni}.json").write_text(json.dumps(out, default=ia._json_default))


def merge() -> None:
    data = {f.stem: json.loads(f.read_text()) for f in sorted(OUT.glob("*.json"))}
    rules = [k for k in next(iter(data.values())) if not k.startswith("_")]
    verdict = {}
    for r in rules:
        ok = {}
        for u, d in data.items():
            x = d[r]
            ok[u] = bool((x["all"]["top5"] or 0) > 0 and (x["all"]["top5_t"] or 0) >= 2.0
                         and (x["h1"]["top5"] or 0) > 0 and (x["h2"]["top5"] or 0) > 0)
        verdict[r] = {"per_universe": ok, "selects": all(ok.values())}
    PUBLISHED.write_text(json.dumps({"generated_at": datetime.now(UTC).isoformat(timespec="seconds"), "doc": __doc__,
                                     "results": data, "verdict": verdict}, ensure_ascii=False, indent=1, default=ia._json_default) + "\n")
    v8.log(f"merged: {[(k, v['selects']) for k, v in verdict.items()]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--universe", choices=st.UNIVERSES)
    ap.add_argument("--merge", action="store_true")
    a = ap.parse_args()
    if a.universe:
        run(a.universe)
    if a.merge:
        merge()
