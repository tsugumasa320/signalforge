"""イザナミ形式のバックテストレポート（結果概要・年別・月別・取引一覧・その他集計・収益率分布）。

入力は「日次の資産合計（含み損益込み）」と「確定取引の一覧」だけ。どの検証モジュールの結果にも使える。
取引一覧の各要素は少なくとも pnl / entry_date / exit_date / cost を持つこと（ticker・shares・
entry_px・exit_px があれば取引一覧と銘柄別にも出る）。取引のない戦略（1321 の持ち方の違いなど）は
取引系の項目を None にし、資産曲線から出せる項目だけを返す。

項目と計算式はイザナミのサポートサイト（最適分散投資-結果概要）に合わせた。違いは次のとおり。
- 平均保有期間は営業日数（仕掛け日=0、翌営業日=1）。
- 「ペイオフレシオ」はイザナミ表記では総利益÷総損失（=PF）なので、PFとは別に一般的な
  平均利益÷平均損失も「損益レシオ」として出す。
- 勝率で引き分け（損益0円）は勝ちに数える（イザナミと同じ）。
- 年率シャープレシオ（日次・無リスク金利0）とPFは研究ルールにより必ず出す。
- 最大含み損・運用リスク率・未約定回数は取引ごとの日次データが要るので出さない。
"""
from __future__ import annotations

import math
from itertools import pairwise
from typing import Any

import numpy as np
import pandas as pd

TRADING_DAYS = 252
RETURN_BINS = (-1.0, -0.20, -0.10, -0.05, -0.02, 0.0, 0.02, 0.05, 0.10, 0.20, 10.0)
HOLD_BINS = ((0, 0, "当日"), (1, 1, "1日"), (2, 3, "2〜3日"), (4, 5, "4〜5日"), (6, 10, "6〜10日"), (11, 21, "11〜21日"), (22, 10**6, "22日以上"))


def _d(ts: Any) -> str | None:
    return None if ts is None or (isinstance(ts, float) and math.isnan(ts)) else pd.Timestamp(ts).strftime("%Y-%m-%d")


def _r(x: Any, n: int = 4) -> Any:
    if x is None:
        return None
    x = float(x)
    return None if not math.isfinite(x) else round(x, n)


def sharpe(eq: pd.Series) -> float | None:
    r = eq.pct_change().dropna()
    if len(r) < 2 or r.std() == 0:
        return None
    return round(float(r.mean() / r.std() * math.sqrt(TRADING_DAYS)), 3)


def drawdowns(eq: pd.Series) -> dict[str, Any]:
    """最大DD（深さ）と最長DD（期間）。日数は営業日。"""
    eq = eq.dropna()
    if eq.empty:
        return {}
    peak = eq.cummax()
    dd_yen = eq - peak
    trough = dd_yen.idxmin()
    start = eq.loc[:trough].idxmax()
    after = eq.loc[trough:]
    rec = after[after >= eq.loc[start]]
    end = rec.index[0] if len(rec) else None
    pos = {d: i for i, d in enumerate(eq.index)}
    # 最長DD: 高値を更新しない区間で最も長いもの
    under = (eq < peak).to_numpy()
    best = (0, None, None)
    i = 0
    n = len(eq)
    while i < n:
        if under[i]:
            j = i
            while j < n and under[j]:
                j += 1
            length = j - i + 1  # 直前の高値の日から数える
            if length > best[0]:
                best = (length, eq.index[i - 1] if i > 0 else eq.index[i], eq.index[j] if j < n else None)
            i = j
        else:
            i += 1
    return {
        "max_dd_yen": _r(dd_yen.min(), 0),
        "max_dd_pct": _r((eq / peak - 1).min()),
        "max_dd_day": _d(trough),
        "max_dd_start": _d(start),
        "max_dd_end": _d(end),
        "max_dd_start_equity": _r(eq.loc[start], 0),
        "max_dd_days": pos[trough] - pos[start],
        "max_dd_recovery_days": (pos[end] - pos[trough]) if end is not None else None,
        "longest_dd_start": _d(best[1]),
        "longest_dd_end": _d(best[2]),
        "longest_dd_days": best[0] if best[1] is not None else 0,
    }


def _streaks(wins: list[bool]) -> tuple[int, int]:
    mw = ml = cw = cl = 0
    for w in wins:
        cw, cl = (cw + 1, 0) if w else (0, cl + 1)
        mw, ml = max(mw, cw), max(ml, cl)
    return mw, ml


def trades_frame(trades: list[dict[str, Any]], cal: pd.DatetimeIndex | None = None) -> pd.DataFrame:
    """取引一覧を表にする。entry_i/exit_i しかない場合は cal で日付に直す。"""
    if not trades:
        return pd.DataFrame(columns=["entry_date", "exit_date", "hold_days", "pnl", "ret", "cost"])
    t = pd.DataFrame(trades)
    if "entry_date" not in t and cal is not None:
        t["entry_date"] = cal[t["entry_i"].to_numpy()]
        t["exit_date"] = cal[t["exit_i"].to_numpy()]
    if "hold_days" not in t:
        if {"entry_i", "exit_i"} <= set(t.columns):
            t["hold_days"] = t["exit_i"] - t["entry_i"]
        else:
            t["hold_days"] = np.nan
    t["entry_date"] = pd.to_datetime(t["entry_date"])
    t["exit_date"] = pd.to_datetime(t["exit_date"])
    t["ret"] = t["pnl"] / t["cost"]
    return t.sort_values(["exit_date", "entry_date"]).reset_index(drop=True)


def summary(eq: pd.Series, trades: pd.DataFrame | None, *, initial: float) -> dict[str, Any]:
    """イザナミの「結果概要」に相当する項目。"""
    eq = eq.dropna()
    years = (eq.index[-1] - eq.index[0]).days / 365.25
    final = float(eq.iloc[-1])
    daily = eq.diff().dropna()
    out: dict[str, Any] = {
        "period_start": _d(eq.index[0]),
        "period_end": _d(eq.index[-1]),
        "initial": initial,
        "final": _r(final, 0),
        "net_pnl": _r(final - initial, 0),
        "total_return": _r(final / initial - 1),
        # 年率は他の検証表と同じく検証初日の資産からの複利（1321系は初日の値動きぶん運用金額とずれる）
        "cagr": (_r((final / float(eq.iloc[0])) ** (1 / years) - 1) if final > 0 else -1.0) if years > 0 else None,
        "sharpe": sharpe(eq),
        "profit_factor_daily": _r(daily[daily > 0].sum() / -daily[daily < 0].sum(), 3) if (daily < 0).any() else None,
        "win_rate_daily": _r((daily > 0).mean()),
        "recovery_factor": None,
    }
    out.update(drawdowns(eq))
    if out.get("max_dd_yen"):
        out["recovery_factor"] = _r((final - initial) / -out["max_dd_yen"], 2)
    keys = ("trades", "wins", "losses", "win_rate", "avg_win_pct", "avg_win_yen", "avg_loss_pct", "avg_loss_yen",
            "expectancy_pct", "expectancy_yen", "median_ret", "std_win_pct", "std_loss_pct", "gross_profit", "gross_loss",
            "profit_factor", "payoff_ratio", "avg_hold_days", "avg_hold_days_win", "avg_hold_days_loss", "total_hold_days",
            "max_win_pct", "max_loss_pct", "max_win_yen", "max_loss_yen", "max_consec_wins", "max_consec_losses")
    for k in keys:
        out[k] = None
    if trades is None or trades.empty:
        return out
    w = trades[trades["pnl"] >= 0]
    lo = trades[trades["pnl"] < 0]
    gp, gl = float(w["pnl"].sum()), float(-lo["pnl"].sum())
    mw, ml = _streaks((trades["pnl"] >= 0).tolist())
    out.update({
        "trades": len(trades),
        "wins": len(w),
        "losses": len(lo),
        "win_rate": _r(len(w) / len(trades)),
        "avg_win_pct": _r(w["ret"].mean()) if len(w) else None,
        "avg_win_yen": _r(w["pnl"].mean(), 0) if len(w) else None,
        "avg_loss_pct": _r(lo["ret"].mean()) if len(lo) else None,
        "avg_loss_yen": _r(lo["pnl"].mean(), 0) if len(lo) else None,
        "expectancy_pct": _r(trades["ret"].mean()),
        "expectancy_yen": _r(trades["pnl"].mean(), 0),
        "median_ret": _r(trades["ret"].median()),
        "std_win_pct": _r(w["ret"].std()) if len(w) > 1 else None,
        "std_loss_pct": _r(lo["ret"].std()) if len(lo) > 1 else None,
        "gross_profit": _r(gp, 0),
        "gross_loss": _r(-gl, 0),
        "profit_factor": _r(gp / gl, 3) if gl > 0 else None,
        "payoff_ratio": _r(w["pnl"].mean() / -lo["pnl"].mean(), 3) if len(w) and len(lo) else None,
        "avg_hold_days": _r(trades["hold_days"].mean(), 2),
        "avg_hold_days_win": _r(w["hold_days"].mean(), 2) if len(w) else None,
        "avg_hold_days_loss": _r(lo["hold_days"].mean(), 2) if len(lo) else None,
        "total_hold_days": int(trades["hold_days"].sum()) if trades["hold_days"].notna().all() else None,
        "max_win_pct": _r(trades["ret"].max()),
        "max_loss_pct": _r(trades["ret"].min()),
        "max_win_yen": _r(trades["pnl"].max(), 0),
        "max_loss_yen": _r(trades["pnl"].min(), 0),
        "max_consec_wins": mw,
        "max_consec_losses": ml,
    })
    return out


def yearly(eq: pd.Series, trades: pd.DataFrame | None) -> list[dict[str, Any]]:
    """イザナミの「通年レポート」。取引は手仕舞い日の年に数える。DDは年内の高値から、年度開始資金に対する率。"""
    eq = eq.dropna()
    rows = []
    prev_end = None
    for y, e in eq.groupby(eq.index.year):
        start_eq = float(prev_end) if prev_end is not None else float(e.iloc[0])
        path = pd.concat([pd.Series([start_eq]), e.reset_index(drop=True)])
        dd_yen = float((path - path.cummax()).min())
        row = {
            "year": int(y),
            "start_equity": _r(start_eq, 0),
            "pnl": _r(float(e.iloc[-1]) - start_eq, 0),
            "return": _r(float(e.iloc[-1]) / start_eq - 1),
            "sharpe": sharpe(pd.concat([pd.Series([start_eq], index=[e.index[0] - pd.Timedelta(days=1)]), e])),
            "max_dd_yen": _r(dd_yen, 0),
            "max_dd_pct": _r(dd_yen / start_eq),
            "profit_factor": None,
            "win_rate": None,
            "trades": None,
        }
        d = path.diff().dropna()
        row["profit_factor_daily"] = _r(d[d > 0].sum() / -d[d < 0].sum(), 3) if (d < 0).any() else None
        if trades is not None and not trades.empty:
            t = trades[trades["exit_date"].dt.year == y]
            gl = float(-t.loc[t["pnl"] < 0, "pnl"].sum())
            w, lo = t[t["pnl"] >= 0], t[t["pnl"] < 0]
            row.update({
                "trades": len(t),
                "win_rate": _r((t["pnl"] >= 0).mean()) if len(t) else None,
                "profit_factor": _r(w["pnl"].sum() / gl, 3) if gl > 0 else None,
                "avg_win_pct": _r(w["ret"].mean()) if len(w) else None,
                "avg_loss_pct": _r(lo["ret"].mean()) if len(lo) else None,
                "expectancy_pct": _r(t["ret"].mean()) if len(t) else None,
            })
        rows.append(row)
        prev_end = e.iloc[-1]
    return rows


def monthly_returns(eq: pd.Series) -> dict[str, dict[str, float | None]]:
    """年×月の月間騰落率（{年: {"1": r, ..., "12": r}}）。"""
    eq = eq.dropna()
    me = eq.resample("ME").last().dropna()
    first = pd.Series([float(eq.iloc[0])], index=[me.index[0] - pd.offsets.MonthEnd(1)])
    r = pd.concat([first, me]).pct_change().dropna()
    out: dict[str, dict[str, float | None]] = {}
    for ts, v in r.items():
        out.setdefault(str(ts.year), {})[str(ts.month)] = _r(v)
    return out


def monthly_equity(eq: pd.Series) -> dict[str, float]:
    me = eq.dropna().resample("ME").last().dropna()
    return {ts.strftime("%Y-%m"): _r(v, 0) for ts, v in me.items()}


def _group_stats(t: pd.DataFrame) -> dict[str, Any]:
    gl = float(-t.loc[t["pnl"] < 0, "pnl"].sum())
    return {
        "trades": len(t),
        "win_rate": _r((t["pnl"] >= 0).mean()) if len(t) else None,
        "avg_ret": _r(t["ret"].mean()) if len(t) else None,
        "pnl": _r(t["pnl"].sum(), 0),
        "profit_factor": _r(t.loc[t["pnl"] >= 0, "pnl"].sum() / gl, 3) if gl > 0 else None,
    }


def by_holding(trades: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for lo, hi, label in HOLD_BINS:
        t = trades[(trades["hold_days"] >= lo) & (trades["hold_days"] <= hi)]
        if len(t):
            rows.append({"bucket": label, **_group_stats(t)})
    return rows


def by_ticker(trades: pd.DataFrame, top: int = 30) -> list[dict[str, Any]]:
    if "ticker" not in trades:
        return []
    rows = [{"ticker": k, **_group_stats(g)} for k, g in trades.groupby("ticker")]
    rows.sort(key=lambda r: -(r["pnl"] or 0))
    return rows[:top] + [r for r in rows[-top:] if r not in rows[:top]] if len(rows) > 2 * top else rows


def return_distribution(trades: pd.DataFrame) -> list[dict[str, Any]]:
    labels = []
    for a, b in pairwise(RETURN_BINS):
        if a <= -1:
            labels.append(f"{b:+.0%}未満")
        elif b >= 10:
            labels.append(f"{a:+.0%}以上")
        else:
            labels.append(f"{a:+.0%}〜{b:+.0%}")
    cut = pd.cut(trades["ret"], bins=list(RETURN_BINS), right=False, labels=labels)
    counts = cut.value_counts().reindex(labels, fill_value=0)
    n = max(1, len(trades))
    return [{"bin": k, "count": int(v), "share": _r(v / n)} for k, v in counts.items()]


def trade_list(trades: pd.DataFrame) -> list[dict[str, Any]]:
    rows = []
    for r in trades.itertuples(index=False):
        d = r._asdict()
        rows.append({
            "ticker": d.get("ticker"),
            "entry_date": _d(d["entry_date"]),
            "exit_date": _d(d["exit_date"]),
            "hold_days": None if pd.isna(d["hold_days"]) else int(d["hold_days"]),
            "shares": None if d.get("shares") is None else int(d["shares"]),
            "entry_px": _r(d.get("entry_px"), 2),
            "exit_px": _r(d.get("exit_px"), 2),
            "cost": _r(d["cost"], 0),
            "pnl": _r(d["pnl"], 0),
            "ret": _r(d["ret"]),
        })
    return rows


def report(eq: pd.Series, trades: list[dict[str, Any]] | None, *, initial: float, cal: pd.DatetimeIndex | None = None,
           include_trades: bool = False) -> dict[str, Any]:
    """1戦略ぶんのレポート一式。"""
    eq = eq.dropna()
    t = trades_frame(trades, cal) if trades is not None else None
    if t is not None:
        t = t[t["exit_date"] >= eq.index[0]]
    has_trades = t is not None and not t.empty
    out = {
        "summary": summary(eq, t, initial=initial),
        "yearly": yearly(eq, t),
        "monthly_returns": monthly_returns(eq),
        "monthly_equity": monthly_equity(eq),
        "by_holding": by_holding(t) if has_trades else [],
        "by_ticker": by_ticker(t) if has_trades else [],
        "return_distribution": return_distribution(t) if has_trades else [],
    }
    if include_trades and has_trades:
        out["trades"] = trade_list(t)
    return out


SUMMARY_LABELS = (
    ("period_start", "検証開始日"), ("period_end", "検証終了日"), ("initial", "運用金額（円）"),
    ("trades", "総取引回数"), ("avg_hold_days", "平均保有期間（営業日）"), ("win_rate", "勝率"),
    ("wins", "利益取引数"), ("losses", "損失取引数"),
    ("avg_win_pct", "平均利益（率）"), ("avg_win_yen", "平均利益（円）"),
    ("avg_loss_pct", "平均損失（率）"), ("avg_loss_yen", "平均損失（円）"),
    ("expectancy_pct", "期待値（率）"), ("expectancy_yen", "期待値（円）"), ("median_ret", "損益率中央値（トレード毎）"),
    ("std_win_pct", "利益の標準偏差"), ("std_loss_pct", "損失の標準偏差"),
    ("gross_profit", "利益（円）"), ("gross_loss", "損失（円）"), ("net_pnl", "損益（円）"), ("final", "最終運用資金（円）"),
    ("total_return", "利益率（通算）"), ("cagr", "利回り（年率）"),
    ("profit_factor", "プロフィットファクター（取引）"), ("profit_factor_daily", "プロフィットファクター（日次）"),
    ("sharpe", "シャープレシオ（年率）"), ("payoff_ratio", "損益レシオ（平均利益÷平均損失）"), ("recovery_factor", "リカバリーファクター"),
    ("win_rate_daily", "勝率（日毎）"),
    ("max_win_pct", "最大利益率（1取引）"), ("max_loss_pct", "最大損失率（1取引）"),
    ("max_win_yen", "最大利益（円・1取引）"), ("max_loss_yen", "最大損失（円・1取引）"),
    ("max_consec_wins", "最大連勝"), ("max_consec_losses", "最大連敗"),
    ("avg_hold_days_win", "勝ち取引の平均保有期間"), ("avg_hold_days_loss", "負け取引の平均保有期間"), ("total_hold_days", "保有期間合計"),
    ("max_dd_pct", "最大DD（率）"), ("max_dd_yen", "最大DD（円）"), ("max_dd_day", "最大DD日"),
    ("max_dd_start", "最大DD開始日"), ("max_dd_end", "最大DD終了日（回復日）"), ("max_dd_start_equity", "最大DD開始資金（円）"),
    ("max_dd_days", "最大DD期間（営業日）"), ("max_dd_recovery_days", "最大DDからの回復期間（営業日）"),
    ("longest_dd_start", "最長DD開始日"), ("longest_dd_end", "最長DD終了日"), ("longest_dd_days", "最長DD期間（営業日）"),
)


def fund_metrics(eq: pd.Series, bench: pd.Series) -> dict[str, Any]:
    """投資信託と同じ物差し：基準価額（開始=1万円）、1・3・5・10年リターン（年率）、超過リターン、
    トラッキングエラー、インフォメーションレシオ、暦年で勝った年数（2026-12-05 追加）。"""
    eq = eq.dropna()
    b = bench.reindex(eq.index).ffill().dropna()
    eq = eq.reindex(b.index)
    out: dict[str, Any] = {}
    end = eq.index[-1]
    for yrs in (1, 3, 5, 10):
        start = end - pd.DateOffset(years=yrs)
        if eq.index[0] > start + pd.Timedelta(days=20):
            out[f"ret_{yrs}y"] = None
            out[f"bench_{yrs}y"] = None
            continue
        e0 = eq[eq.index >= start].iloc[0]
        b0 = b[b.index >= start].iloc[0]
        out[f"ret_{yrs}y"] = _r((eq.iloc[-1] / e0) ** (1 / yrs) - 1)
        out[f"bench_{yrs}y"] = _r((b.iloc[-1] / b0) ** (1 / yrs) - 1)
    re, rb = eq.pct_change().dropna(), b.pct_change().dropna()
    diff = (re - rb).dropna()
    te = float(diff.std() * math.sqrt(TRADING_DAYS))
    out["excess_annual"] = _r(float(diff.mean() * TRADING_DAYS))
    out["tracking_error"] = _r(te)
    out["information_ratio"] = _r(float(diff.mean() * TRADING_DAYS) / te, 3) if te > 0 else None
    cov = float(np.cov(re.reindex(rb.index).fillna(0), rb)[0, 1]) if len(rb) > 2 else None
    out["beta"] = _r(cov / float(rb.var()), 3) if cov is not None and rb.var() > 0 else None
    ye, yb = eq.groupby(eq.index.year).last(), b.groupby(b.index.year).last()
    pe, pb = pd.concat([pd.Series([eq.iloc[0]]), ye]).pct_change().dropna(), pd.concat([pd.Series([b.iloc[0]]), yb]).pct_change().dropna()
    years = [{"year": int(y), "fund": _r(pe.iloc[i]), "bench": _r(pb.iloc[i])} for i, y in enumerate(ye.index)]
    out["years"] = years
    out["years_won"] = sum(1 for y in years if y["fund"] is not None and y["bench"] is not None and y["fund"] > y["bench"])
    out["nav"] = {ts.strftime("%Y-%m"): round(float(v), 0) for ts, v in (eq / eq.iloc[0] * 10000).resample("ME").last().dropna().items()}
    return out
