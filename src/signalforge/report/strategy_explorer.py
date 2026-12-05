"""戦略エクスプローラー（research/explorer.html）：検証結果をブラウザで絞り込み・並べ替え・比較できるページ。

データは data/published の JSON から作って HTML に埋め込む（外部ライブラリなし。グラフは素の SVG）。
- signal_test_verification.json   : 資金を考えないシグナル検証（全戦略×対象銘柄）
- data/paper/forward_tests/*.json : フォワード口座。決済済みの取引を「1取引100万円」に直し、同じルールのバックテストの線の後ろにつなげる
（2026-12-05 ユーザーの判断で、資金ありの検証（投資信託方式）は画面から外し、資金を考えない検証だけにした）
"""
from __future__ import annotations

import itertools
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from signalforge.report.static_html import wrap_page

PUB = Path("data/published")


def _load(name: str) -> dict[str, Any] | None:
    p = PUB / name
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _r(x: Any, n: int = 4) -> Any:
    return round(x, n) if isinstance(x, (int, float)) else x


FORWARD_MAP = {  # バックテストのキー → フォワード口座（同じルール）。口座の JSON に "backtest_key" があればそれも使う
    "BNF@U300": "bnf_deep_kairi_20",
    "1321": "nikkei_hold",
    "TOPIX": "topix_hold",
}


def _forward_books() -> dict[str, Any]:
    out = {}
    for f in sorted(Path("data/paper/forward_tests").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        eq = [(e["date"], e["equity"]) for e in d.get("equity", []) if e.get("equity") is not None]
        out[d.get("strategy", f.stem)] = {"label": d.get("label", f.stem), "start": d.get("start_date"), "bt": d.get("backtest_key"),
                                          "d": [x[0] for x in eq], "v": [round(x[1], 0) for x in eq]}
    return out


def _season(curves: dict[str, dict[str, float]]) -> list[dict[str, Any]]:
    by = {m: [] for m in range(1, 13)}
    months = sorted(curves)
    for a, b in itertools.pairwise(months):
        if curves[a] and curves[b]:
            by[int(b[5:7])].append(curves[b] / curves[a] - 1)
    return [{"avg": _r(sum(v) / len(v), 5) if v else None, "pos": _r(sum(1 for x in v if x > 0) / len(v), 3) if v else None,
             "n": len(v)} for v in (by[m] for m in range(1, 13))]


def _forward_cum(rows_keys: set[str]) -> dict[str, Any]:
    """フォワード口座の決済済みの取引を「1取引100万円」に直した損益の累計（万円）。バックテストの線の後ろにつなげる。"""
    fw = _forward_books_raw()
    link = dict(FORWARD_MAP)
    for name, d in fw.items():
        if d.get("backtest_key"):
            link[d["backtest_key"]] = name
    out = {}
    for key, name in link.items():
        d = fw.get(name)
        if d is None or key not in rows_keys:
            continue
        rets, open_cost = [], {}
        for f in d.get("fills", []):
            if f.get("side") == "buy":
                open_cost[f["ticker"]] = open_cost.get(f["ticker"], 0.0) + float(f["shares"]) * float(f["price"]) * 1.00105
            elif f.get("side") == "sell" and f.get("pnl") is not None and open_cost.get(f["ticker"]):
                rets.append((f["date"], float(f["pnl"]) / open_cost.pop(f["ticker"])))
            elif f.get("side") == "short_open_cover_close" and f.get("pnl") is not None:
                rets.append((f["date"], float(f["pnl"]) / (float(f["shares"]) * float(f["entry"]))))
        days = [e["date"] for e in d.get("equity", [])]
        if not days:
            continue
        by_day: dict[str, float] = {}
        for day, r in rets:
            by_day[day] = by_day.get(day, 0.0) + r * 100  # 万円（1取引100万円）
        cum, v = 0.0, []
        for day in days:
            cum += by_day.get(day, 0.0)
            v.append(round(cum, 1))
        out[key] = {"label": d.get("label", name), "start": d.get("start_date"), "d": days, "v": v, "n": len(rets)}
    return out


def _forward_books_raw() -> dict[str, Any]:
    out = {}
    for f in sorted(Path("data/paper/forward_tests").glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        out[d.get("strategy", f.stem)] = d
    return out


# 戦略ごとの「誰が払っているか」「普遍的か」（仮説）。詳しくは docs/edges.md（エッジの台帳）。先に一致したものを使う
COUNTERPARTY = (
    {"prefixes": ("S_STOPHIGH", "S_HICLOSE10", "S_TOPGAIN", "S_YORIZOKO"), "edge": "E1", "conf": "中",
     "who": "前日に急騰した銘柄をニュース・SNS・ランキングで見つけ、翌朝の寄りに成行で飛びつく人の高値買い。"
            "寄りが高くつき、日中は利益確定とデイトレの売りで押し戻される。",
     "universal": "注目の偏りという人の行動に根ざし、中国株のストップ高研究（Chen et al.）でも同じ現象。前半・後半、上位300・上位1000、"
                  "定義を変えても残り、注目度が高い定義ほど効く。ただし効く銘柄ほど貸株が少なく、実際に売れるか・空売り料が未確認。"},
    {"prefixes": ("BNF3",), "edge": "E2", "conf": "中〜高",
     "who": "追証・損切り・パニック・機関のリスク削減で、値段を問わず一斉に売る人の安売り（買い手が値引きを受け取る）。",
     "universal": "流動性を出す側が対価をもらう構図で、荒れた相場ほど反転の利益が大きい研究、ニュースのない下げは戻る研究（Chan 2003）と一致。"
                  "「同時に条件を満たす銘柄が多い日だけ」という絞り込みはデータを見て決めたので、フォワードで要確認。"},
    {"prefixes": ("RSI2", "BNF", "PULL3", "DROP7", "BBREV", "VOTE", "SIMPLEREV"), "edge": "E2・E3", "conf": "中（絞り込みが必要）",
     "who": "急落時に投げ売りする人（追証・損切り・パニック）の安売り。ただし1〜数銘柄だけの下げのときは、戻りを期待して買う自分たちが払う側になる。",
     "universal": "市場全体が売られた日の戻り（E2）は普遍的でありうるが、個別の悪材料の下げ（E3）は戻らない（Chan 2003）。"
                  "このデータでも、同時シグナルが少ない日はゼロ〜マイナス。上場廃止銘柄が入っていないので、潰れる株をつかむリスクは過小に見えている。"},
    {"prefixes": ("TVOTE", "DUKE", "DON20", "DON55", "MACD", "GC", "HIGHVOL", "PRICE52"), "edge": "E5（＋E4）", "conf": "低〜中",
     "who": "上がり始めた株を早く売ってしまう人（含み益はすぐ確定する）と、新しい情報への反応が遅い投資家。"
            "翌朝の寄りで買うと、同じシグナルを見て寄りに飛びつく人と一緒に高く買うことになる（引け買いの方が良い：E4）。",
     "universal": "モメンタムは世界中で報告されるが、日本は例外的に弱い（Asness 2011）。2016〜2026年の上昇相場に依存している恐れ。"
                  "横ばい相場では「だまし」が続き自分が払う側になる。TVOTE5 は多数決の閾値を1つずらすと前半が大きく崩れる（山の頂上の疑い）。"},
    {"prefixes": ("OCGAP", "COWEAK"), "edge": "E2・E3", "conf": "低",
     "who": "夜間の悪材料やパニックで、寄りに成行で投げる人の安売り。寄りの売りすぎが日中に戻る分を受け取る。",
     "universal": "仕組みは流動性提供と同じだが、寄り付きのギャップについての研究の裏付けは弱い。本当に悪い材料のときは日中も下げ続ける。"},
    {"prefixes": ("COSTRONG",), "edge": "E4", "conf": "低",
     "who": "翌朝の寄りに買いに来る人。強く引けた銘柄は翌朝さらに高く寄りやすい。",
     "universal": "夜間に超過リターンが生まれる研究（Lou, Polk & Skouras 2019）と同じ方向。ただしストップ高で引けた銘柄は買えないので除くと効果は小さい。"},
    {"prefixes": ("LOWVOL",), "edge": "E6", "conf": "中〜高",
     "who": "損をする人というより、値動きの大きい株を割高に買ってくれる人（宝くじ的な株を好む個人、レバレッジを使えない機関）。",
     "universal": "世界中の市場で報告（低ボラティリティ・アノマリー、Frazzini & Pedersen など）。指数に勝つ戦略ではなく、組み合わせの DD を下げる部品。"},
    {"prefixes": ("EXRIGHTS",), "edge": "—", "conf": "低",
     "who": "配当・株主優待の権利を取りに、権利付き最終日の前に買いに来る人。その前に買って、買いが集まったところで売る。",
     "universal": "権利付き最終日の前の上昇は日本でよく知られているが、知られているぶん先回りが増えて効果が小さくなりやすい。"},
    {"prefixes": ("MOM", "MREV", "NR7", "VOLBRK", "LOW"), "edge": "なし", "conf": "—",
     "who": "誰が払っているのか説明できない（1取引の平均がほぼゼロかマイナス）。",
     "universal": "エッジではないと判断（docs/edges.md「エッジではなかったもの」）。"},
)


def counterparty(key: str) -> dict[str, str] | None:
    name = key.split("@")[0].split("・")[0]
    for c in COUNTERPARTY:
        if any(name.startswith(p) for p in c["prefixes"]):
            return {k: c[k] for k in ("edge", "conf", "who", "universal")}
    return None


def _fund_row(key: str, name: str, uni: str, style: str, mt: dict[str, Any], fund: dict[str, Any], *,
              x2: float | None, passed: bool | None, gates: dict[str, bool] | None, trades: dict[str, Any] | None) -> dict[str, Any]:
    nav = fund.get("nav", {})
    return {"key": key, "name": name, "uni": uni, "style": style, "pass": passed, "gates": gates,
            "cagr": mt.get("cagr_pct"), "h1": mt.get("first_half_cagr_pct"), "h2": mt.get("second_half_cagr_pct"),
            "sh": mt.get("sharpe"), "pf": mt.get("profit_factor_daily"), "dd": mt.get("max_dd_pct"), "x2": x2,
            "ex": _r(fund.get("excess_annual")), "te": _r(fund.get("tracking_error")), "ir": fund.get("information_ratio"),
            "beta": fund.get("beta"), "won": fund.get("years_won"), "ny": len(fund.get("years", [])),
            "r1": fund.get("ret_1y"), "r3": fund.get("ret_3y"), "r5": fund.get("ret_5y"), "r10": fund.get("ret_10y"),
            "years": [[y["year"], _r(y["fund"]), _r(y["bench"])] for y in fund.get("years", [])],
            "trades": (trades or {}).get("trades"), "win": (trades or {}).get("win_rate"), "tpf": (trades or {}).get("profit_factor"),
            "rf": mt.get("recovery_factor"), "who": counterparty(key),
            "m": list(nav), "v": list(nav.values())}


def build_fund() -> dict[str, Any]:
    """2段目：資金ありの検証（資産の10%ずつ・最大10銘柄・空いているお金は現金）。指数の持ちっぱなしは参考。"""
    cap = _load("capital_all_verification.json") or {}
    sig = _load("signal_test_verification.json") or {}
    names = {r["key"]: r for r in sig.get("results", [])}
    rows = []
    for r in cap.get("results", []):
        g = cap.get("gates", {}).get(r["key"], {})
        n = names.get(r["key"], {})
        mt = r["cash"]
        rows.append(_fund_row(r["key"], r["name"], r.get("universe_name") or n.get("universe_name", ""),
                              r.get("style") or n.get("style", "その他"), mt, mt.get("fund", {}),
                              x2=r.get("cash_2x_cagr_pct"), passed=bool(g.get("passed")), gates=g.get("gates"),
                              trades={k: mt.get(k) for k in ("trades", "win_rate", "profit_factor")}))
    bench = {}
    for key, lab in (("topix_buy_hold", "TOPIX"), ("1321_buy_hold", "1321")):
        b = cap.get("benchmarks", {}).get(key)
        if b:
            bench[lab] = _fund_row(lab, f"{lab}を持ちっぱなし", "—", "指数", b, b.get("fund", {}), x2=None, passed=None,
                                   gates=None, trades=None)
    label = {r["key"]: f"{r['name']}（{r['uni']}）" for r in rows}
    combos = [{"keys": c["keys"], "names": [label.get(k, k) for k in c["keys"]], "cagr": c["cagr_pct"], "dd": c["max_dd_pct"],
               "rf": c["recovery_factor"], "sh": c["sharpe_monthly"], "m": list(c["nav"]), "v": list(c["nav"].values())}
              for c in cap.get("combos", [])]
    fw = _forward_books_raw()
    link = dict(FORWARD_MAP)
    for name, d in fw.items():
        if d.get("backtest_key"):
            link[d["backtest_key"]] = name
    forward = {}
    for k, v in link.items():
        d = fw.get(v)
        eq = [(e["date"], e["equity"]) for e in (d or {}).get("equity", []) if e.get("equity") is not None]
        if eq:
            forward[k] = {"label": d.get("label", v), "d": [x[0] for x in eq], "v": [round(x[1], 0) for x in eq]}
    return {"rows": rows, "bench": bench, "combos": combos, "forward": forward, "n": len(rows)}


EDGE_CARDS = (
    {"id": "E1", "title": "急騰した銘柄は、翌日の日中に押し戻される（空売り）", "conf": "中",
     "where": "前日にストップ高・急騰した銘柄の、翌日の寄り→引け",
     "who": "ニュース・SNS・ランキングで一晩のうちに注目し、翌朝の寄りに成行で飛びつく人の高値買い",
     "universal": "注目の偏りという人の行動に根ざす。中国株のストップ高研究でも同じ現象。前半・後半、上位300・1000、定義を変えても残る。"
                  "ただし効く銘柄ほど貸株が少なく、実際に売れるかが未確認"},
    {"id": "E2", "title": "市場全体の投げ売りの後は戻る（BNF型の本当のエッジ）", "conf": "中〜高",
     "where": "多くの銘柄（対象の3%以上、特に10%以上）が同じ日に25日線から大きく下に離れた日の、その後数日〜10日",
     "who": "追証・損切り・パニック・機関のリスク削減で、値段を問わず一斉に売る人の安売り（買い手が値引きを受け取る）",
     "universal": "流動性提供の対価という制度に根ざす構図。荒れた相場ほど反転の利益が大きい研究、ニュースのない下げは戻る研究（Chan 2003）と一致。"
                  "BNF型で同時シグナル10%以上の日は1取引+9.5%、1%未満の日は−1.3%。閾値（3%・10%）はデータを見て決めた"},
    {"id": "E3", "title": "個別の大きな下げ（市場は平穏）は戻らない＝逆張りの落とし穴", "conf": "中〜高",
     "where": "1〜数銘柄だけが大きく下げた日", "who": "ここでは戻りを期待して買う側（自分たち）が払う。個別の悪材料が少しずつ織り込まれる",
     "universal": "悪いニュースの後は下げが続く研究（Chan 2003）と一致。逆張りの各戦略で、同時シグナルが少ない日はゼロ〜マイナス"},
    {"id": "E4", "title": "シグナルの翌朝は高く寄る＝引けで買う方が得", "conf": "中",
     "where": "シグナル日の引け→翌日の寄り（多くの買い戦略で平均+0.1〜0.6%）",
     "who": "同じシグナルを見て翌朝の寄りに成行で買う人の高値買い（翌寄りで買うと自分もその一人になる）",
     "universal": "株の超過リターンの多くが夜間に生まれる研究（Lou, Polk & Skouras 2019）と一致。ほぼ全ての買い戦略で引け買いの方が良い"},
    {"id": "E5", "title": "上昇トレンドが揃った銘柄を引けで買う（順張り：多数決8つ中5つ以上）", "conf": "低〜中",
     "where": "トレンド条件の多くを満たした銘柄の、その後数週間",
     "who": "上がり始めた株を早く売ってしまう人（ディスポジション効果）、新しい情報への反応が遅い投資家",
     "universal": "モメンタムは世界中で報告されるが、日本は例外的に弱い（Asness 2011）。保有日数・損切りをずらしても13.6〜20.0%で台地に近いが、"
                  "多数決の閾値を1つずらすと前半が大きく崩れる（4つ以上：前半−0.1%、5つ：+17.4%、6つ：+7.5%）。前半の強さは偶然の可能性"},
    {"id": "E6", "title": "値動きの小さい株はリスクの割に儲かる（低ボラ株）", "conf": "中〜高",
     "where": "過去60日の値動きが小さい10銘柄", "who": "値動きの大きい株を割高に買う人（宝くじ的な株を好む個人、レバレッジを使えない機関）",
     "universal": "世界中の市場で報告（低ボラティリティ・アノマリー）。このデータでも最大DD −21〜−24%と浅い。指数に勝つ部品ではなく、組み合わせのDDを下げる部品"},
    {"id": "E7", "title": "年末の損出し売りの反動", "conf": "中",
     "where": "年内受渡しの最終日に、年初来−30%以下の銘柄（特に小型株）を買い、約7営業日",
     "who": "損失を確定するために、値段を問わず12月に売る人（節税目的）",
     "universal": "米国の1月効果（Reinganum 1983）と同じ仕組みで税制に根ざす。小型株で1取引+6.7%、PF 10.5、TOPIX との差+3.5%、前半・後半とも。"
                  "ただし年1回で、上場廃止銘柄が抜けている分だけ有利に偏る"},
    {"id": "E8", "title": "株主優待の権利取りの買い（優待先回り）", "conf": "中",
     "where": "優待の権利付き最終日の約60営業日前から前日まで",
     "who": "権利日の直前に、価格を気にせず優待を取りに買う個人（空売りしにくい銘柄ほど強い）",
     "universal": "日本固有の制度だが需要日が固定。研究（野瀬 2014 など）でも60日前〜前日が最大。1取引+4.2%、PF 1.97、TOPIX との差+0.6%。"
                  "40日前・20日前では弱い。優待一覧が現在のものなので有利に偏る"},
    {"id": "×", "title": "決算後のドリフト（上位1000）はエッジではなかった", "conf": "—",
     "where": "決算翌日に大きく上げた（下げた）銘柄のその後", "who": "（反応の遅い投資家がいるという前提が、大型・中型では成り立っていない）",
     "universal": "決算翌日+5%以上で買うと1取引+1.15%だが、TOPIX を引くと+0.02%。日本で PEAD が弱まったという研究と一致"},
)


def build_loop() -> dict[str, Any]:
    """見直しループ（scripts/verify_loop.py）の結果。ノウハウは docs/lessons.md。"""
    d = _load("improvement_loop.json") or {}
    rows = []
    for r in d.get("results", []):
        mo = r.get("monthly") or {}
        ks = sorted(mo)
        v0 = mo[ks[0]] if ks else 1
        rows.append({k: r.get(k) for k in ("iter", "key", "name", "gates", "passed", "trades", "expectancy_pct", "profit_factor",
                                           "cagr_pct", "h1_cagr_pct", "h2_cagr_pct", "cagr_2x_pct", "max_dd_pct", "sharpe", "pf_capital")}
                    | {"uni": r["key"].split("@")[1], "m": ks, "v": [round(mo[k] / v0 * 10000, 0) for k in ks],
                       "who": counterparty(r["variant"]["base"])})
    pf = _load("portfolio_verification.json") or {}
    for r in pf.get("results", []):
        mo = r.get("monthly") or {}
        ks = sorted(mo)
        v0 = mo[ks[0]] if ks else 1
        name, uni = r["key"].rsplit("@", 1)
        rows.append({"iter": 6 if name.startswith("Q") else 5, "key": r["key"], "name": "【組み合わせ】" + name, "gates": r["gates"],
                     "passed": r["passed"], "trades": None, "expectancy_pct": None, "profit_factor": r.get("profit_factor"),
                     "cagr_pct": r["cagr_pct"], "h1_cagr_pct": r["h1_cagr_pct"], "h2_cagr_pct": r["h2_cagr_pct"],
                     "cagr_2x_pct": r["cagr_2x_pct"], "max_dd_pct": r["max_dd_pct"], "sharpe": r["sharpe"],
                     "pf_capital": r.get("profit_factor"), "uni": uni, "m": ks, "v": [round(mo[k] / v0 * 10000, 0) for k in ks],
                     "who": {"edge": "組み合わせ（" + "・".join(r["parts"]) + (f"＋{r['short']}の空売り" if r.get("short") else "") + "）",
                             "conf": "中" if not r.get("short") else "中（空売りは未確認）",
                             "who": "普段は上がり始めを早く売る人（順張り）、暴落の日は値段を問わず投げる人（逆張り）"
                                    + ("、急騰翌朝に飛びつく人（空売り）" if r.get("short") else ""),
                             "universal": "それぞれの仕組みは docs/edges.md。相手が違うので儲かる時期がずれ、組み合わせると資金の遊びと暴落の弱さを補い合う。"
                                          "主役の順張り（TVOTE5）への依存が大きい点に注意"}})
    iters = dict(d.get("iters", {}))
    iters["5"] = {"lessons": "L14 順張りと投げ売りの日だけの逆張りを同じ口座で動かすと補い合う / L16 暴落の日は手仕舞いより逆張りへの乗り換え",
                  "variants": ["P1〜P7（scripts/verify_portfolio.py）"]}
    iters["6"] = {"lessons": "L15 指数に勝つ買いの組み合わせは、ほぼすべて TVOTE5 に支えられている（TVOTE5 抜きの合格は Q6・上位300だけ）",
                  "variants": ["Q1〜Q6（TVOTE5 を使わない組み合わせ）"]}
    return {"rows": rows, "iters": iters, "edges": list(EDGE_CARDS)}


def build_data() -> dict[str, Any]:
    sig = _load("signal_test_verification.json") or {}
    rob = _load("robustness_verification.json") or {}
    cap = _load("capital_all_verification.json") or {}
    rows = []
    for r in sig.get("results", []):
        g = sig.get("gates", {}).get(r["key"], {})
        rows.append({
            "key": r["key"], "style": r["style"], "name": r["name"], "uni": r["universe_name"], "pass": bool(g.get("passed")),
            "n": r["trades"], "win": _r(r["win_rate"]), "aw": _r(r["avg_win_pct"]), "al": _r(r["avg_loss_pct"]),
            "e": _r(r["expectancy_pct"], 5), "e1": _r(r["h1_expectancy_pct"], 5), "e2": _r(r["h2_expectancy_pct"], 5),
            "e3": _r(r.get("expectancy_slip030_pct"), 5), "pf": r["profit_factor"], "pf1": r["h1_profit_factor"], "pf2": r["h2_profit_factor"],
            "sh": r["curve_sharpe"], "sh1": r["curve_first_half_sharpe"], "sh2": r["curve_second_half_sharpe"],
            "hold": r["avg_hold_days"], "maxpos": r["max_open_positions"], "pnl": r.get("total_pnl"),
            "exn": _r(r.get("all_excess_nikkei"), 5), "ext": _r(r.get("all_excess_topix"), 5),
            "exn1": _r(r.get("h1_excess_nikkei"), 5), "exn2": _r(r.get("h2_excess_nikkei"), 5),
            "ext1": _r(r.get("h1_excess_topix"), 5), "ext2": _r(r.get("h2_excess_topix"), 5),
            "exwin": _r(r.get("excess_nikkei_win_rate"), 4),
            "at": r.get("alpha_topix_t"), "an": r.get("alpha_nikkei_t"), "aa": r.get("alpha_topix_annual"),
            "aan": r.get("alpha_nikkei_annual"), "beta": r.get("beta_topix"), "at2": r.get("x2_alpha_topix_t"),
            "an2": r.get("x2_alpha_nikkei_t"), "dsr": r.get("dsr"), "e2x": _r(r.get("expectancy_2x_pct"), 5),
            "dd": r.get("curve_max_dd_pct"), "gates": g.get("gates"), "beta_note": r.get("note_beta_driven"),
            "who": counterparty(r["key"]),
        })
    cum = {k: v for k, v in (sig.get("cum_vs_index") or {}).items() if v}
    season = {}
    cap_eq = cap.get("monthly_equity", {})
    for key, lab in (("1321_buy_hold", "1321買い持ち"), ("topix_buy_hold", "TOPIX買い持ち")):
        if key in cap_eq:
            season[lab] = _season(cap_eq[key])
    b = sig.get("benchmark", {})
    return {
        "generated": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "period": "2016-12-01〜（直近10年）",
        "bench": {"sh1": b.get("first_half_sharpe"), "sh2": b.get("second_half_sharpe"), "sh": b.get("sharpe")},
        "rows": rows, "cum": cum, "forward": _forward_cum({r["key"] for r in rows}), "fund": build_fund(), "loop": build_loop(), "n_trials_signal": len(rows),
        "season": season,
        "n_trials": (sig.get("method") or {}).get("n_trials") or ((rob.get("n_trials") or 0) + len(rows)),
    }


PAGE_CSS = """
.ex-tabs{display:flex;gap:.4rem;flex-wrap:wrap;margin:0 0 1rem}
.ex-tabs button{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:6px;padding:.45rem .8rem;cursor:pointer;font-size:.9rem}
.ex-tabs button.on{background:var(--accent);border-color:var(--accent)}
.ex-panel{display:none}.ex-panel.on{display:block}
.ex-filters{display:flex;gap:.6rem 1.1rem;flex-wrap:wrap;align-items:center;margin:.5rem 0 1rem;font-size:.86rem}
.ex-filters label{cursor:pointer}
.ex-filters select,.ex-filters input[type=text]{background:var(--card);color:var(--text);border:1px solid #334155;border-radius:4px;padding:.2rem .4rem}
.ex-table{width:100%;border-collapse:collapse;font-size:.82rem}
.ex-table th{position:sticky;top:0;background:#0b1220;cursor:pointer;user-select:none;white-space:nowrap;text-align:right;padding:.4rem .5rem;border-bottom:1px solid #334155}
.ex-table th.l,.ex-table td.l{text-align:left}
.ex-table td{text-align:right;padding:.35rem .5rem;border-bottom:1px solid #1e293b;white-space:nowrap}
.ex-table tr:hover td{background:#16233a}.ex-table tr.sel td{background:#1d3357}
.ex-wrap{max-height:520px;overflow:auto;border:1px solid #334155;border-radius:8px}
.pos{color:var(--green)}.neg{color:var(--red)}.mut{color:var(--muted)}
.badge{display:inline-block;padding:.05rem .45rem;border-radius:9px;font-size:.72rem}
.badge.ok{background:#14532d;color:#bbf7d0}.badge.ng{background:#3f1d1d;color:#fecaca}.badge.ref{background:#334155;color:#cbd5e1}.badge.fw{background:#1e3a8a;color:#bfdbfe}
.tag-rev{color:#93c5fd}.tag-trend{color:#fca5a5}.tag-oc{color:#fde68a}.tag-oth{color:#c4b5fd}.tag-idx{color:#cbd5e1}
.ex-card{background:var(--card);border:1px solid #334155;border-radius:8px;padding:1rem;margin:1rem 0}
.ex-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:.6rem}
.ex-kv label{display:block;font-size:.72rem;color:var(--muted)}.ex-kv b{font-size:1.1rem}
.ex-note{color:var(--muted);font-size:.8rem}
.ex-svg{width:100%;height:auto;display:block}
.ex-legend{display:flex;flex-wrap:wrap;gap:.3rem 1rem;font-size:.8rem;margin-top:.3rem}
.ex-legend span{cursor:pointer}.ex-legend i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:4px;vertical-align:middle}
.crit{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:.6rem;margin:.6rem 0}
.crit div{background:#0b1220;border:1px solid #334155;border-radius:6px;padding:.6rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:.6rem}
.tile{background:#f8fafc;color:#0f172a;border-radius:6px;padding:.45rem .55rem .3rem;cursor:pointer;border:2px solid transparent}
.tile:hover{border-color:#3b82f6}.tile.on{border-color:#f97316}
.tile h4{margin:0;font-size:.74rem;line-height:1.25;height:2.5em;overflow:hidden}
.tile .sub{font-size:.68rem;color:#475569;margin:.1rem 0}
.tile .st{display:flex;gap:.5rem;font-size:.68rem;color:#334155;flex-wrap:wrap}
.tile .st b{color:#0f172a}
.tile .p{color:#15803d}.tile .n{color:#b91c1c}
.tile.bench{background:#e2e8f0}
.tag-short{color:#f9a8d4}
"""

PAGE_JS = r"""
const D = JSON.parse(document.getElementById('ex-data').textContent);
const COLORS = ['#94a3b8','#3b82f6','#f97316','#22c55e','#a855f7','#eab308','#ec4899','#14b8a6','#ef4444'];
const pct = (x, d=1) => x == null ? '—' : (x*100).toFixed(d) + '%';
const pp = (x, d=1) => x == null ? '—' : Number(x).toFixed(d) + '%';
const num = (x, d=2) => x == null ? '—' : Number(x).toFixed(d);
const man = x => x == null ? '—' : (Math.abs(x) >= 10000 ? (x/10000).toFixed(2) + '億' : Math.round(x).toLocaleString() + '万');
const cls = x => x == null ? 'mut' : (x > 0 ? 'pos' : (x < 0 ? 'neg' : ''));
const styleCls = s => ({'逆張り':'tag-rev','順張り':'tag-trend','寄り引け':'tag-oc','指数':'tag-idx','空売り上乗せ':'tag-short','売り':'tag-short'}[s] || 'tag-oth');
function el(tag, attrs={}, html='') { const e = document.createElement(tag); Object.entries(attrs).forEach(([k,v]) => e.setAttribute(k, v)); e.innerHTML = html; return e; }
document.querySelectorAll('.ex-tabs button').forEach(b => b.onclick = () => {
  document.querySelectorAll('.ex-tabs button').forEach(x => x.classList.toggle('on', x === b));
  document.querySelectorAll('.ex-panel').forEach(p => p.classList.toggle('on', p.id === b.dataset.p));
});
const niceStep = s => { s = s || 1; const p = 10 ** Math.floor(Math.log10(s)); return p * [1,2,2.5,5,10].find(m => m*p >= s); };

// ---- small chart for tiles: main line, optional reference lines, optional forward segment (daily) shaded
function spark(main, refs=[], fw=null, {zero=false, log=false}={}) {
  if (log) { const L10 = s => s && ({...s, v: s.v.map(v => v > 0 ? Math.log10(v) : null)}); main = L10(main); refs = refs.map(L10); fw = fw && {...L10(fw), start: fw.start}; }
  const W = 260, H = 110, L = 4, R = 4, T = 6, B = 14;
  const t = s => s.m.map(m => Date.parse(m.length === 7 ? m + '-15' : m));
  const all = [main, ...refs, ...(fw ? [fw] : [])];
  const xs = all.flatMap(t), x0 = Math.min(...xs), x1 = Math.max(...xs);
  const vs = all.flatMap(s => s.v).filter(v => v != null);
  let lo = Math.min(...vs, zero ? 0 : Infinity), hi = Math.max(...vs, zero ? 0 : -Infinity);
  if (lo === hi) { lo -= 1; hi += 1; }
  const x = d => L + (W-L-R) * (d - x0) / ((x1 - x0) || 1), y = v => T + (H-T-B) * (1 - (v-lo)/((hi-lo) || 1));
  const path = s => { const tt = t(s); let d = '', pen = false; s.v.forEach((v,i) => { if (v == null) { pen = false; return; } d += (pen?'L':'M') + x(tt[i]).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); return d; };
  let svg = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}">`;
  if (fw) { const fx = x(t(fw)[0]); svg += `<rect x="${fx}" y="${T}" width="${W-R-fx}" height="${H-T-B}" fill="#dbeafe"/><text x="${fx+2}" y="${T+9}" font-size="8" fill="#1d4ed8">フォワード</text>`; }
  if (zero && lo < 0 && hi > 0) svg += `<line x1="${L}" x2="${W-R}" y1="${y(0)}" y2="${y(0)}" stroke="#94a3b8" stroke-width=".6"/>`;
  refs.forEach(r => svg += `<path d="${path(r)}" fill="none" stroke="${r.color || '#cbd5e1'}" stroke-width="1"/>`);
  svg += `<path d="${path(main)}" fill="none" stroke="${main.color || '#2563eb'}" stroke-width="1.6"/>`;
  if (fw) svg += `<path d="${path(fw)}" fill="none" stroke="#1d4ed8" stroke-width="1.8"/>`;
  const y0 = new Date(x0).getFullYear(), y1 = new Date(x1).getFullYear();
  for (let yy = y0 + 1; yy <= y1; yy += 2) svg += `<text x="${x(Date.parse(yy+'-01-01'))}" y="${H-3}" font-size="8" fill="#64748b" text-anchor="middle">${yy}</text>`;
  return svg + '</svg>';
}
// ---- big charts
function lineChart(target, series, {title='', yfmt=null, zero=false, log=false}={}) {
  const W = 900, H = 340, L = 70, R = 16, T = 34, B = 30;
  const months = [...new Set(series.flatMap(s => s.m))].sort();
  const idx = new Map(months.map((m,i) => [m,i]));
  const off = new Set();
  function draw() {
    const all = series.filter((s,i) => !off.has(i)).flatMap(s => s.v).filter(v => v != null && (!log || v > 0));
    let lo = Math.min(...all, zero ? 0 : Infinity), hi = Math.max(...all, zero ? 0 : -Infinity);
    const f = yfmt || (v => v.toLocaleString());
    let ticks, t0, t1, tf = v => v;
    if (log) {
      tf = v => Math.log10(v); t0 = Math.log10(lo); t1 = Math.log10(hi); ticks = [];
      for (let k = Math.floor(t0); k <= Math.ceil(t1); k++) [1,2,5].forEach(m => { const v = m * 10 ** k; if (v >= lo / 1.2 && v <= hi * 1.2) ticks.push(v); });
      t0 = Math.min(t0, ...ticks.map(Math.log10)); t1 = Math.max(t1, ...ticks.map(Math.log10));
    } else {
      const step = niceStep((hi-lo)/5); t0 = Math.floor(lo/step)*step; t1 = Math.ceil(hi/step)*step; ticks = [];
      for (let t = t0; t <= t1 + 1e-9; t += step) ticks.push(t);
    }
    const x = i => L + (W-L-R) * i / Math.max(1, months.length-1), y = v => T + (H-T-B) * (1 - (tf(v)-t0)/(t1-t0 || 1));
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    ticks.forEach(t => { s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="${Math.abs(t)<1e-9?'#64748b':'#334155'}"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${f(t)}</text>`; });
    months.forEach((m,i) => { if (m.endsWith('-01') && (+m.slice(0,4)) % 2 === 1) s += `<text x="${x(i)}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${m.slice(0,4)}</text>`; });
    series.forEach((ser, k) => { if (off.has(k)) return; let d = '', pen = false; ser.m.forEach((m,j) => { const v = ser.v[j]; if (v == null || (log && v <= 0)) { pen = false; return; } d += (pen ? 'L' : 'M') + x(idx.get(m)).toFixed(1) + ' ' + y(v).toFixed(1); pen = true; }); s += `<path d="${d}" fill="none" stroke="${ser.color || COLORS[k % COLORS.length]}" stroke-width="2"/>`; });
    target.innerHTML = s + '</svg>';
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${ser.color || COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}
function barChart(target, cats, series, {title='', fmt=v => pct(v,1)}={}) {
  const W = 900, H = 300, L = 64, R = 16, T = 34, B = 30;
  const off = new Set();
  function draw() {
    const vis = series.map((s,i) => [s,i]).filter(([s,i]) => !off.has(i));
    const all = vis.flatMap(([s]) => s.v).filter(v => v != null);
    const lo = Math.min(0, ...all), hi = Math.max(0, ...all);
    const step = niceStep((hi-lo)/5 || 0.01), t0 = Math.floor(lo/step)*step, t1 = Math.ceil(hi/step)*step;
    const y = v => T + (H-T-B) * (1 - (v-t0)/(t1-t0 || 1));
    const band = (W-L-R)/cats.length, bw = Math.min(18, band*0.8/Math.max(1,vis.length));
    let s = `<svg class="ex-svg" viewBox="0 0 ${W} ${H}"><text x="${L}" y="20" fill="#e2e8f0" font-size="14">${title}</text>`;
    for (let t = t0; t <= t1 + 1e-9; t += step) s += `<line x1="${L}" x2="${W-R}" y1="${y(t)}" y2="${y(t)}" stroke="${Math.abs(t)<1e-12?'#64748b':'#334155'}"/><text x="${L-6}" y="${y(t)+4}" fill="#94a3b8" font-size="11" text-anchor="end">${fmt(t)}</text>`;
    cats.forEach((c,j) => {
      vis.forEach(([ser,k],q) => { const v = ser.v[j]; if (v == null) return; const x = L + j*band + (band - vis.length*bw)/2 + q*bw; s += `<rect x="${x}" y="${y(Math.max(0,v))}" width="${bw-1}" height="${Math.max(.5,Math.abs(y(v)-y(0)))}" fill="${COLORS[k % COLORS.length]}"><title>${c} ${ser.name}: ${fmt(v)}</title></rect>`; });
      s += `<text x="${L + j*band + band/2}" y="${H-10}" fill="#94a3b8" font-size="11" text-anchor="middle">${c}</text>`;
    });
    target.innerHTML = s + '</svg>';
    const lg = el('div', {class:'ex-legend'});
    series.forEach((ser,k) => { const sp = el('span', {}, `<i style="background:${COLORS[k % COLORS.length]}"></i>${ser.name}`); sp.style.opacity = off.has(k) ? .35 : 1; sp.onclick = () => { off.has(k) ? off.delete(k) : off.add(k); draw(); }; lg.appendChild(sp); });
    target.appendChild(lg);
  }
  draw();
}

// ---- tab 2段目: 資金あり（資産の10%ずつ・最大10銘柄・空いているお金は現金）。フォワードは後ろにつなげる
const F = D.fund, FB = F.bench;
let fSel = null;
const isLog = () => document.getElementById('fd-log').checked;
const pc = (x, d=1) => x == null ? '—' : Number(x).toFixed(d) + '%';
// フォワード口座の資産を、開始月の直前のバックテスト基準価額につなげる
function withForward(r) {
  const f = F.forward[r.key];
  if (!f || !f.d.length) return {bt: {m: r.m, v: r.v}, fw: null};
  const cut = f.d[0].slice(0, 7);
  const m = [], v = [];
  r.m.forEach((mm, i) => { if (mm < cut) { m.push(mm); v.push(r.v[i]); } });
  const base = v.length ? v[v.length-1] : 10000, f0 = f.v[0] || 1;
  return {bt: {m, v}, fw: {m: [m.length ? m[m.length-1] + '-28' : f.d[0], ...f.d], v: [base, ...f.v.map(x => x / f0 * base)], start: f.d[0], label: f.label}};
}
function fRows() {
  const uni = document.getElementById('fd-uni').value;
  const onlyPass = document.getElementById('fd-pass').checked, q = document.getElementById('fd-q').value.trim();
  const st = new Set([...document.querySelectorAll('.fd-style:checked')].map(x => x.value));
  return F.rows.filter(r => st.has(r.style) && (!uni || r.uni === uni) && (!onlyPass || r.pass) && (!q || r.name.includes(q)));
}
function benchLines(m) {
  const pick = (b, color) => ({m: b.m, v: b.v, color});
  return [FB['1321'] && pick(FB['1321'], '#94a3b8'), FB['TOPIX'] && pick(FB['TOPIX'], '#eab308')].filter(Boolean);
}
function renderFundTiles() {
  const key = document.getElementById('fd-sort').value;
  const rows = fRows().sort((a,b) => (b[key] ?? -1e9) - (a[key] ?? -1e9));
  document.getElementById('fd-count').textContent = `${rows.length} 通り（合格 ${rows.filter(r=>r.pass).length}）`;
  const box = document.getElementById('fd-tiles'); box.innerHTML = '';
  const benchTiles = Object.values(FB).map(b => ({...b, isBench: true}));
  [...benchTiles, ...rows].forEach(r => {
    const {bt, fw} = withForward(r);
    const t = el('div', {class:'tile' + (fSel === r.key ? ' on' : '') + (r.isBench ? ' bench' : '')}, `<h4><span class="${styleCls(r.style)}" style="filter:brightness(.7)">${r.style}</span> ${r.name}</h4>
      <div class="sub">${r.uni}${r.pass ? ' <span class="badge ok">合格</span>' : ''}${fw ? ' <span class="badge fw">フォワード中</span>' : ''}</div>${whoTag(r.who)}
      ${spark({...bt, color: r.isBench ? '#475569' : '#2563eb'}, r.isBench ? [] : benchLines(), fw, {log: isLog()})}
      <div class="st"><span>年利 <b class="${r.cagr>0?'p':'n'}">${pc(r.cagr)}</b></span><span>最大DD <b>${pc(r.dd,0)}</b></span><span>RF <b>${num(r.rf)}</b></span><span>PF <b>${num(r.tpf ?? r.pf)}</b></span><span>Sharpe <b>${num(r.sh)}</b></span></div>`);
    t.onclick = () => { fSel = r.key; showFund(r); renderFundTiles(); };
    box.appendChild(t);
  });
}
function showFund(r) {
  const box = document.getElementById('fd-detail'), {bt, fw} = withForward(r);
  let peak = -Infinity; const dd = r.v.map(v => { peak = Math.max(peak, v); return (v / peak - 1); });
  const T = FB.TOPIX || {}, N = FB['1321'] || {};
  const per = [['1年', 'r1'], ['3年（年率）', 'r3'], ['5年（年率）', 'r5'], ['10年（年率）', 'r10']].map(([l,k]) => `<tr><td class="l">${l}</td><td class="${cls(r[k])}">${pct(r[k])}</td><td>${pct(T[k])}</td><td>${pct(N[k])}</td><td class="${cls(r[k]-T[k])}">${r[k]==null||T[k]==null?'—':pct(r[k]-T[k])}</td></tr>`).join('');
  const yrs = r.years.map(([y,f,b]) => `<tr><td class="l">${y}</td><td class="${cls(f)}">${pct(f)}</td><td>${pct(b)}</td><td class="${cls(f-b)}">${pct(f-b)}</td><td>${f > b ? '○' : '×'}</td></tr>`).join('');
  const gl = {'1_edge_in_signal_test':'1段目：資金を考えない検証で優位性あり','2_cagr_beats_both':'全期間でTOPIX・日経に勝つ','3_both_halves_beat_both':'前半・後半ともTOPIX・日経に勝つ','4_beats_both_at_2x':'コスト2倍でもTOPIX・日経に勝つ'};
  const gates = r.gates ? Object.entries(r.gates).map(([k,v]) => `<span class="badge ${v?'ok':'ng'}">${v?'○':'×'} ${gl[k]||k}</span>`).join(' ') : '';
  box.innerHTML = `<div class="ex-card"><h3>${r.name} <span class="mut">／ ${r.uni}</span> ${r.pass?'<span class="badge ok">合格</span>':''}</h3><p>${gates}</p>${whoCard(r.who)}
   <div class="ex-grid">${[['年利（全期間）',pc(r.cagr)],['前半／後半',pc(r.h1)+'／'+pc(r.h2)],['コスト2倍の年利',pc(r.x2)],['最大DD',pc(r.dd)],['リカバリーファクター',num(r.rf)],['PF（取引）',num(r.tpf)],['Sharpe',num(r.sh)],['取引回数／勝率',r.trades==null?'—':r.trades.toLocaleString()+'回／'+pct(r.win)],['TOPIXの年利／最大DD',pc((FB.TOPIX||{}).cagr)+'／'+pc((FB.TOPIX||{}).dd)],['1321の年利／最大DD',pc((FB['1321']||{}).cagr)+'／'+pc((FB['1321']||{}).dd)]].map(([l,v]) => `<div class="ex-kv"><label>${l}</label><b>${v}</b></div>`).join('')}</div>
   <div id="fd-chart"></div><div id="fd-dd"></div>
   <div class="ex-grid" style="grid-template-columns:1fr 1fr;align-items:start">
    <div><h4>期間別リターン（指数との比較）</h4><table class="ex-table"><tr><th class="l">期間</th><th>戦略</th><th>TOPIX</th><th>1321</th><th>対TOPIX</th></tr>${per}</table></div>
    <div><h4>年ごとのリターン（対TOPIX）</h4><div class="ex-wrap" style="max-height:300px"><table class="ex-table"><tr><th class="l">年</th><th>戦略</th><th>TOPIX</th><th>差</th><th>勝ち</th></tr>${yrs}</table></div></div>
   </div>
   <p class="ex-note">基準価額は開始時を1万円とした月末の値（ドローダウンも月末の値で計算するため、日次の最大DDより浅く見えます）。${fw ? `青い背景の部分が ${fw.start} からのフォワードテスト（実際に毎日記録している口座）で、開始月の直前のバックテストの値につなげています。` : 'フォワードテストが始まると、この線の後ろに続けて描かれます。'}</p></div>`;
  const ser = [{name:'戦略（バックテスト）', m:bt.m, v:bt.v, color:'#3b82f6'}];
  if (fw) ser.push({name:'戦略（フォワード）', m:fw.m.map(x => x.slice(0,7)), v:fw.v, color:'#22c55e'});
  if (!r.isBench) { if (N.m) ser.push({name:'1321を持ちっぱなし', m:N.m, v:N.v, color:'#94a3b8'}); if (T.m) ser.push({name:'TOPIXを持ちっぱなし', m:T.m, v:T.v, color:'#eab308'}); }
  lineChart(document.getElementById('fd-chart'), ser, {title:'基準価額（開始時＝1万円）' + (isLog() ? '・対数目盛' : ''), yfmt: v => Math.round(v).toLocaleString(), log: isLog()});
  const tdd = (b) => { let p = -Infinity; return b.v.map(v => { p = Math.max(p, v); return v / p - 1; }); };
  const dser = [{name:'戦略', m:r.m, v:dd, color:'#ef4444'}];
  if (!r.isBench && T.m) dser.push({name:'TOPIX', m:T.m, v:tdd(T), color:'#eab308'});
  lineChart(document.getElementById('fd-dd'), dser, {title:'ドローダウン（高値からの下落率）', yfmt: v => pct(v,0), zero:true});
  box.scrollIntoView({behavior:'smooth', block:'start'});
}

// ---- 組み合わせ（資金を等分して2〜3本を同時に動かす）
function renderCombos() {
  const box = document.getElementById('fd-combos'); if (!box) return; box.innerHTML = '';
  if (!F.combos.length) { box.innerHTML = '<p class="ex-note">合格した戦略がすべて同じ分類（売り）・同じ系統のため、組み合わせはありません。</p>'; return; }
  F.combos.forEach(c => {
    const t = el('div', {class:'tile'}, `<h4>${c.names.join(' ＋ ')}</h4><div class="sub">資金を${c.keys.length}等分</div>
      ${spark({m:c.m, v:c.v, color:'#7c3aed'}, benchLines(), null, {log: isLog()})}
      <div class="st"><span>年利 <b class="${c.cagr>0?'p':'n'}">${pc(c.cagr)}</b></span><span>最大DD <b>${pc(c.dd,0)}</b></span><span>RF <b>${num(c.rf)}</b></span><span>Sharpe <b>${num(c.sh)}</b></span></div>`);
    box.appendChild(t);
  });
}

// ---- 見直しループ
function renderLoop() {
  const L = D.loop, box = document.getElementById('lp-tiles'); if (!box) return;
  const key = document.getElementById('lp-sort').value;
  const rows = L.rows.slice().sort((a,b) => (b[key] ?? -1e9) - (a[key] ?? -1e9));
  const ed = document.getElementById('lp-edges');
  ed.innerHTML = L.edges.map(e => `<div class="ex-card" style="margin:.4rem 0"><b>${e.id} ${e.title}</b> <span class="badge ref">確信度 ${e.conf}</span>
    <div style="margin-top:.3rem"><b>どこ：</b>${e.where}</div><div><b>誰が払うか：</b>${e.who}</div><div><b>普遍的か：</b>${e.universal}</div></div>`).join('');
  const it = document.getElementById('lp-iters');
  it.innerHTML = Object.entries(L.iters).map(([k,v]) => `<div class="ex-card" style="margin:.4rem 0"><b>${k}回目</b>：${v.lessons}<div class="ex-note">試した改良版：${v.variants.join('、')}</div></div>`).join('');
  box.innerHTML = '';
  const gl = {'1_edge':'1段目','2_cagr_beats_both':'全期間で指数に勝つ','3_both_halves_beat_both':'前半・後半とも','4_beats_both_at_2x':'コスト2倍でも'};
  rows.forEach(r => {
    const g = Object.entries(r.gates||{}).map(([k,v]) => `<span class="badge ${v?'ok':'ng'}" style="font-size:.6rem">${v?'○':'×'}${gl[k]||k}</span>`).join(' ');
    const t = el('div', {class:'tile'}, `<h4>${r.name} <span class="mut">（${r.iter}回目）</span></h4><div class="sub">${r.uni} ${r.passed?'<span class="badge ok">合格</span>':''}</div>
      ${spark({m:r.m, v:r.v, color:'#2563eb'}, benchLines(), null, {log:true})}
      <div class="st"><span>年利 <b class="${r.cagr_pct>0?'p':'n'}">${pc(r.cagr_pct)}</b>（${pc(r.h1_cagr_pct)}／${pc(r.h2_cagr_pct)}）</span><span>最大DD <b>${pc(r.max_dd_pct,0)}</b></span><span>PF <b>${num(r.pf_capital)}</b></span><span>Sharpe <b>${num(r.sharpe)}</b></span><span>1取引 <b>${pct(r.expectancy_pct,2)}</b></span></div><div style="margin-top:.2rem">${g}</div>${r.who ? `<details style="margin-top:.3rem;font-size:.7rem"><summary>エッジ ${r.who.edge}・確信度 ${r.who.conf}：誰が払う／普遍的か</summary><div><b>誰が払っているか：</b>${r.who.who}</div><div><b>普遍的か：</b>${r.who.universal}</div></details>` : ''}`);
    box.appendChild(t);
  });
}

// ---- tab 1B: 戦略のタイル（同じ日に同額で1321・TOPIXを持った場合の線を重ねる）
let tileSel = null;
const fStyle = new Set(['逆張り','順張り','寄り引け','その他','売り']);
function filtered() {
  const uni = document.getElementById('f-uni').value, onlyPass = document.getElementById('f-pass').checked, q = document.getElementById('f-q').value.trim();
  return D.rows.filter(r => fStyle.has(r.style) && (!uni || r.uni === uni) && (!onlyPass || r.pass) && (!q || r.name.includes(q)));
}
// フォワードの「1取引100万円の損益の累計」を、開始月の直前のバックテストの値につなげる
function fwSeries(key, c) {
  const f = D.forward[key]; if (!f || !f.d.length) return {bt: c, fw: null};
  const cut = f.d[0].slice(0, 7), idx = c.m.filter(m => m < cut).length;
  const bt = {m: c.m.slice(0, idx), s: c.s.slice(0, idx), n: c.n.slice(0, idx), t: c.t.slice(0, idx)};
  const base = idx ? c.s[idx-1] : 0;
  return {bt, fw: {m: [idx ? c.m[idx-1] + '-28' : f.d[0], ...f.d], v: [base, ...f.v.map(v => base + v)], start: f.d[0], n: f.n}};
}
const tcls = t => t == null ? 'mut' : (t >= 3 ? 'p' : (t < 0 ? 'n' : ''));
// 誰が払っているか・普遍的か（docs/edges.md）
function whoCard(w) {
  if (!w) return '';
  return `<div class="ex-card" style="margin:.4rem 0;background:#0b1220"><div><b>エッジ：</b>${w.edge} <span class="badge ref">確信度 ${w.conf}</span></div>
    <div style="margin-top:.25rem"><b>誰が払っているか：</b>${w.who}</div><div style="margin-top:.25rem"><b>普遍的か：</b>${w.universal}</div></div>`;
}
const whoTag = w => w ? `<div class="sub" title="${w.who}｜${w.universal}">エッジ ${w.edge}・確信度 ${w.conf}</div>` : '';
// 参考の注意書き（合否には使わない）
function noteHtml(r) {
  const out = [];
  if (r.beta_note) out.push('<span class="badge ref" title="指数の値動きの大きさ（β）を差し引くと超過が残らない">⚠ リスクの取りすぎで儲けている可能性（αのt値がマイナス）</span>');
  if (r.pass && (r.dsr ?? 0) < 0.95) out.push('<span class="badge ref" title="これまでに試した数を考えると、偶然でもこの程度の成績は出うる">⚠ 偶然の可能性あり（DSR ' + num(r.dsr) + '）</span>');
  return out.length ? ' ' + out.join(' ') : '';
}
function renderSigTiles() {
  const key = document.getElementById('sig-sort').value;
  const rows = filtered().sort((a,b) => (b[key] ?? -1e9) - (a[key] ?? -1e9));
  document.getElementById('ex-count').textContent = `${rows.length} / ${D.rows.length} 通り（合格 ${rows.filter(r=>r.pass).length}）`;
  const box = document.getElementById('sig-tiles'); box.innerHTML = '';
  rows.forEach(r => {
    const c0 = D.cum[r.key]; if (!c0) return;
    const {bt: c, fw} = fwSeries(r.key, c0);
    const t = el('div', {class:'tile' + (tileSel === r.key ? ' on' : '')}, `<h4><span class="${styleCls(r.style)}" style="filter:brightness(.7)">${r.style}</span> ${r.name}</h4><div class="sub">${r.uni} ${r.pass ? '<span class="badge ok">合格</span>' : ''}${fw ? ' <span class="badge fw">フォワード中</span>' : ''}${r.beta_note ? ' <span class="badge ref">⚠ リスク大</span>' : ''}</div>${whoTag(r.who)}
      ${spark({m:c.m, v:c.s, color:'#2563eb'}, [{m:c.m, v:c.n, color:'#94a3b8'}, {m:c.m, v:c.t, color:'#fcd34d'}], fw, {zero:true})}
      <div class="st"><span>期待値 <b class="${r.e>0?'p':'n'}">${pct(r.e,2)}</b></span><span>対TOPIX <b class="${r.ext>0?'p':'n'}">${pct(r.ext,2)}</b></span><span>対日経 <b class="${r.exn>0?'p':'n'}">${pct(r.exn,2)}</b></span><span>PF <b>${num(r.pf)}</b></span><span>Sharpe <b>${num(r.sh)}</b></span><span>${r.n.toLocaleString()}回</span></div>`);
    t.onclick = () => { tileSel = r.key; showDetail(r.key); renderSigTiles(); };
    box.appendChild(t);
  });
}
function yearDiff(m, v) { const y = {}; m.forEach((mm,i) => { y[mm.slice(0,4)] = v[i]; }); let prev = 0; return Object.entries(y).map(([k,val]) => { const d = val - prev; prev = val; return [k, d]; }); }
function showDetail(key) {
  const r = D.rows.find(x => x.key === key), box = document.getElementById('ex-detail'), c = D.cum[key], fw = fwSeries(key, c).fw;
  const gl = {'1_expectancy_positive_both_halves_at_2x':'コスト2倍でも前半・後半とも期待値プラス','2_beats_nikkei_both_halves_at_2x':'コスト2倍でも前半・後半とも日経（1321）より儲かる','3_beats_topix_both_halves_at_2x':'コスト2倍でも前半・後半とも TOPIX より儲かる'};
  const gates = (r.gates ? Object.entries(r.gates).map(([k,v]) => `<span class="badge ${v?'ok':'ng'}">${v?'○':'×'} ${gl[k]||k}</span>`).join(' ') : '') + noteHtml(r);
  const ex_n = c.s.map((v,i) => v - c.n[i]), ex_t = c.s.map((v,i) => v - c.t[i]);
  let peak = -Infinity; const dd = c.s.map(v => { peak = Math.max(peak, v); return v - peak; });
  const ys = yearDiff(c.m, c.s), yn = yearDiff(c.m, c.n), yt = yearDiff(c.m, c.t);
  const yrows = ys.map(([y,v],i) => `<tr><td class="l">${y}</td><td class="${cls(v)}">${man(v)}</td><td>${man(yn[i][1])}</td><td>${man(yt[i][1])}</td><td>${v > yn[i][1] ? '○' : '×'}</td><td>${v > yt[i][1] ? '○' : '×'}</td></tr>`).join('');
  const wins = ys.filter(([y,v],i) => v > yn[i][1]).length;
  box.innerHTML = `<div class="ex-card"><h3>${r.name} <span class="mut">／ ${r.uni}</span> ${r.pass?'<span class="badge ok">合格</span>':''}</h3>
   <p>${gates}</p>${whoCard(r.who)}
   <div class="ex-grid">${[['取引回数',r.n.toLocaleString()],['勝率',pct(r.win)],['期待値（1取引）',pct(r.e,2)],['期待値（コスト2倍）',pct(r.e2x,2)],['PF',num(r.pf)],['Sharpe',num(r.sh)],['DSR（試行'+D.n_trials+'回で割引）',num(r.dsr)],['最大DD（必要資金比）',pp(r.dd,1)],['対TOPIX α（保有1日あたり）／t値',(r.aa==null?'—':pct(r.aa/245,3))+'／'+num(r.at,1)],['対日経 α（保有1日あたり）／t値',(r.aan==null?'—':pct(r.aan/245,3))+'／'+num(r.an,1)],['β（TOPIX）',num(r.beta)],['対日経の超過（前半／後半）',pct(r.exn,2)+'（'+pct(r.exn1,2)+'／'+pct(r.exn2,2)+'）'],['対TOPIXの超過（前半／後半）',pct(r.ext,2)+'（'+pct(r.ext1,2)+'／'+pct(r.ext2,2)+'）'],['平均保有',num(r.hold,1)+'日']].map(([l,v]) => `<div class="ex-kv"><label>${l}</label><b>${v}</b></div>`).join('')}</div>
   <div id="ex-dchart"></div><div id="ex-xchart"></div><div id="ex-ddchart"></div>
   <h4>年ごとの損益（万円）と指数との勝ち負け <span class="mut">日経に勝った年 ${wins}/${ys.length}</span></h4>
   <div class="ex-wrap" style="max-height:320px"><table class="ex-table"><tr><th class="l">年</th><th>戦略</th><th>同じ日に1321</th><th>同じ日にTOPIX</th><th>対日経</th><th>対TOPIX</th></tr>${yrows}</table></div>
   <p class="ex-note">1取引100万円で条件を満たした銘柄を全部買ったときの損益の累計（資金の上限なし・単純合計）。灰色／黄色の線は、各取引と同じ日・同じタイミングに同じ金額で1321／TOPIXを持った場合。
   α は、保有中の銘柄の平均日次リターンを指数の日次リターンに回帰した切片（指数の値動きで説明できない、保有1日あたりの超過リターン）で、t値は Newey-West（5日）。β がマイナスなら指数と逆に動く（売りなど）。${fw ? `緑の線は ${fw.start} からのフォワードテスト（決済済みの取引を1取引100万円に直した損益）。` : 'フォワードテストが始まると、決済済みの取引の損益がこの線の後ろに続きます。'}</p></div>`;
  const dser = [{name:'戦略（バックテスト）', m:c.m, v:c.s, color:'#3b82f6'}, {name:'同じ日に同額で1321', m:c.m, v:c.n, color:'#94a3b8'}, {name:'同じ日に同額でTOPIX', m:c.m, v:c.t, color:'#eab308'}];
  if (fw) dser.push({name:'フォワード', m:fw.m.map(x => x.slice(0,7)), v:fw.v, color:'#22c55e'});
  lineChart(document.getElementById('ex-dchart'), dser, {title:'損益の累計（万円）', yfmt: v => man(v), zero:true});
  lineChart(document.getElementById('ex-xchart'), [{name:'日経に対する超過', m:c.m, v:ex_n, color:'#22c55e'}, {name:'TOPIXに対する超過', m:c.m, v:ex_t, color:'#a855f7'}], {title:'指数に対する超過損益の累計（万円）：右肩上がりなら指数に勝ち続けている', yfmt: v => man(v), zero:true});
  lineChart(document.getElementById('ex-ddchart'), [{name:'高値からの下落（万円）', m:c.m, v:dd, color:'#ef4444'}], {title:'ドローダウン（損益の累計の最高値からの下落）', yfmt: v => man(v), zero:true});
  box.scrollIntoView({behavior:'smooth', block:'start'});
}

// ---- tab 2: 表
const COLS = [['style','分類','l'], ['name','戦略','l'], ['uni','対象銘柄','l'], ['pass','判定','l'], ['n','取引回数'], ['win','勝率'], ['e','期待値'],
  ['e2x','期待値 コスト2倍'], ['ext','対TOPIX 超過'], ['exn','対日経 超過'], ['pf','PF'], ['sh','Sharpe'], ['e3','期待値 コスト0.3%'], ['at','参考 α t値 TOPIX'], ['an','参考 α t値 日経'], ['dsr','参考 DSR'], ['hold','平均保有日数']];
let sortKey = 'ext', sortDir = -1, picked = new Set();
function renderTable() {
  const rows = filtered();
  rows.sort((a,b) => { const x = a[sortKey], y = b[sortKey]; if (x == null) return 1; if (y == null) return -1; return (x > y ? 1 : x < y ? -1 : 0) * sortDir; });
  const head = '<tr><th class="l">比較</th>' + COLS.map(([k,l,a]) => `<th data-k="${k}" class="${a||''}">${l}${sortKey===k?(sortDir>0?' ▲':' ▼'):''}</th>`).join('') + '</tr>';
  const body = rows.map(r => `<tr data-key="${r.key}" class="${picked.has(r.key)?'sel':''}"><td class="l"><input type="checkbox" ${picked.has(r.key)?'checked':''}></td>
    <td class="l ${styleCls(r.style)}">${r.style}</td><td class="l">${r.name}</td><td class="l">${r.uni}</td>
    <td class="l">${r.pass?'<span class="badge ok">合格</span>':'<span class="mut">—</span>'}</td>
    <td>${r.n.toLocaleString()}</td><td>${pct(r.win)}</td><td class="${cls(r.e)}">${pct(r.e,2)}</td><td class="${cls(r.e2x)}">${pct(r.e2x,2)}</td><td class="${cls(r.ext)}">${pct(r.ext,2)}</td><td class="${cls(r.exn)}">${pct(r.exn,2)}</td><td>${num(r.pf)}</td><td>${num(r.sh)}</td><td class="${cls(r.e3)}">${pct(r.e3,2)}</td>
    <td class="${tcls(r.at)}">${num(r.at,1)}</td><td class="${tcls(r.an)}">${num(r.an,1)}</td><td>${num(r.dsr)}</td><td>${num(r.hold,1)}</td></tr>`).join('');
  const t = document.getElementById('ex-table'); t.innerHTML = head + body;
  t.querySelectorAll('th[data-k]').forEach(th => th.onclick = () => { const k = th.dataset.k; sortDir = sortKey === k ? -sortDir : -1; sortKey = k; renderTable(); });
  t.querySelectorAll('tr[data-key]').forEach(tr => {
    tr.querySelector('input').onclick = ev => { ev.stopPropagation(); const k = tr.dataset.key; picked.has(k) ? picked.delete(k) : picked.add(k); renderTable(); renderCompare(); };
  });
}
function renderCompare() {
  const box = document.getElementById('ex-compare');
  if (!picked.size) { box.innerHTML = '<p class="ex-note">表の左のチェックで最大8つまで選ぶと、損益の累計を重ねて表示します。</p>'; return; }
  const ser = [...picked].slice(0,8).map(k => { const r = D.rows.find(x => x.key === k), c = D.cum[k]; return {name:`${r.name}（${r.uni}）`, m:c.m, v:c.s.map((v,i) => v - c.n[i])}; });
  lineChart(box, ser, {title:'日経に対する超過損益の累計（1取引100万円・万円）', yfmt: v => man(v), zero:true});
}

// ---- tab 4: 月ごとの傾向
function renderSeason() {
  const cats = Array.from({length:12}, (_,i) => (i+1)+'月'), names = Object.keys(D.season);
  barChart(document.getElementById('ex-season-avg'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.avg)})), {title:'月ごとの平均利益率'});
  barChart(document.getElementById('ex-season-pos'), cats, names.map(n => ({name:n, v:D.season[n].map(x => x.pos)})), {title:'その月がプラスだった割合', fmt: v => pct(v,0)});
}

const funis = [...new Set(F.rows.map(r => r.uni))];
document.getElementById('fd-uni').innerHTML = '<option value="">すべての対象銘柄</option>' + funis.map(u => `<option>${u}</option>`).join('');
['fd-uni','fd-pass','fd-q','fd-sort','fd-log'].forEach(id => document.getElementById(id).addEventListener('input', () => { renderFundTiles(); renderCombos(); if (fSel) { const r = [...F.rows, ...Object.values(FB)].find(x => x.key === fSel); if (r) showFund(r); } }));
document.querySelectorAll('.fd-style').forEach(cb => cb.onchange = renderFundTiles);
document.getElementById('lp-sort').addEventListener('input', renderLoop);
const unis = [...new Set(D.rows.map(r => r.uni))];
document.getElementById('f-uni').innerHTML = '<option value="">すべての対象銘柄</option>' + unis.map(u => `<option>${u}</option>`).join('');
const rerender = () => { renderFundTiles(); renderCombos(); renderLoop(); renderSigTiles(); renderTable(); };
document.querySelectorAll('.f-style').forEach(cb => cb.onchange = () => { cb.checked ? fStyle.add(cb.value) : fStyle.delete(cb.value); rerender(); });
['f-uni','f-pass','f-q','sig-sort'].forEach(id => document.getElementById(id).addEventListener('input', rerender));
renderFundTiles(); renderCombos(); renderLoop(); renderSigTiles(); renderTable(); renderCompare(); renderSeason();
"""


def render_body(data: dict[str, Any]) -> str:
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f"""<style>{PAGE_CSS}</style>
<p class="ex-note">検証期間は {data['period']}。前半＝〜2020年、後半＝2021年〜。本ページは研究目的で、投資助言ではありません。<a href="index.html">検証状況のページに戻る</a></p>
<div class="ex-tabs">
 <button class="on" data-p="p-tiles">1段目：優位性（資金を考えない）</button>
 <button data-p="p-fund">2段目：実際の成績（資金あり）</button>
 <button data-p="p-loop">見直しループ</button>
 <button data-p="p-list">表で見る・比較</button>
 <button data-p="p-season">月ごとの傾向</button>
</div>
<section id="p-tiles" class="ex-panel on">
 <h3>1段目：ルールに優位性があるか（イザナミ方式・資金を考えない）</h3>
 <p class="ex-note">青＝戦略（条件を満たした銘柄を全部1取引100万円で買ったときの損益の累計）。灰色＝同じ日・同じタイミングに同じ金額で1321（日経平均）を持った場合、黄色＝TOPIXの場合。フォワードテスト中の戦略は、青い背景の部分に実際の成績が続きます。<br>
 <b>合格（優位性あり）</b>＝売買コストを2倍にしても、2016〜2020年と2021〜2026年の両方で1取引の平均損益がプラス。合格したルールを「2段目」で資金ありで回します。<br>
 参考（合否には使わない）：指数との比較（同じ日に同額で持った場合の超過）、<b>⚠ リスクの取りすぎ</b>＝指数の値動きの大きさを差し引くと超過が残らない（α の t値がマイナス）、<b>⚠ 偶然の可能性</b>＝試した数（{data['n_trials']}通り）を考えると偶然でも出うる成績（DSR&lt;0.95）。</p>
 <div class="ex-card" style="background:#1e3a5f;border-color:#3b82f6"><b>試した数：</b>この表は {data['n_trials_signal']} 通り。パラメータ調整なども含め、これまでに {data['n_trials']} 通り試しています。数が多いほど偶然の「合格」も混ざります（「⚠ 偶然の可能性」の表示）。</div>
 <div class="ex-filters">
  <span>分類：</span>
  <label><input type="checkbox" class="f-style" value="逆張り" checked> <span class="tag-rev">逆張り</span></label>
  <label><input type="checkbox" class="f-style" value="順張り" checked> <span class="tag-trend">順張り</span></label>
  <label><input type="checkbox" class="f-style" value="寄り引け" checked> <span class="tag-oc">寄り引け</span></label>
  <label><input type="checkbox" class="f-style" value="その他" checked> <span class="tag-oth">その他</span></label>
  <label><input type="checkbox" class="f-style" value="売り" checked> <span class="tag-short">売り</span></label>
  <select id="f-uni"></select>
  <label><input type="checkbox" id="f-pass"> 合格だけ</label>
  <input type="text" id="f-q" placeholder="戦略名で絞り込み">
  並べ替え：<select id="sig-sort"><option value="ext">対TOPIXの超過</option><option value="exn">対日経の超過</option><option value="e2x">期待値（コスト2倍）</option><option value="at">α t値（TOPIX）</option><option value="dsr">DSR</option><option value="exn2">後半の対日経の超過</option><option value="sh">Sharpe</option><option value="e">期待値</option><option value="e2">後半の期待値</option><option value="pf">PF</option><option value="win">勝率</option><option value="n">取引回数</option><option value="pnl">損益合計</option></select>
  <span id="ex-count" class="mut"></span>
 </div>
 <div id="ex-detail"></div>
 <div class="tiles" id="sig-tiles"></div>
</section>
<section id="p-fund" class="ex-panel">
 <h3>2段目：実際の成績（資金あり）</h3>
 <p class="ex-note">資産の10%ずつ・最大10銘柄まで・1株単位で売買し、空いているお金は現金のまま、という形で10年間回したときの資産（開始時＝1万円）。
 候補が多い日は売買代金の多い順。日本の個人のシストレで一般的な形で、評価は<b>年利・最大ドローダウン・リカバリーファクター（純利益÷最大DD）</b>が中心。
 灰色＝1321（日経平均）、黄色＝TOPIXを初日に買って全期間持ち続けた場合。フォワードテスト中の戦略は、線の後ろに<b style="color:#1d4ed8">青い背景</b>で実際の成績が続きます。<br>
 <b>合格</b>＝①1段目（資金を考えない検証）で優位性あり ②TOPIX・日経を全期間持ち続けた場合より年利が高い ③前半・後半でも両方に勝つ ④売買コスト2倍でも両方に勝つ。</p>
 <div class="ex-filters">
  <span>分類：</span>
  <label><input type="checkbox" class="fd-style" value="逆張り" checked> <span class="tag-rev">逆張り</span></label>
  <label><input type="checkbox" class="fd-style" value="順張り" checked> <span class="tag-trend">順張り</span></label>
  <label><input type="checkbox" class="fd-style" value="寄り引け" checked> <span class="tag-oc">寄り引け</span></label>
  <label><input type="checkbox" class="fd-style" value="その他" checked> <span class="tag-oth">その他</span></label>
  <label><input type="checkbox" class="fd-style" value="売り" checked> <span class="tag-short">売り</span></label>
  <select id="fd-uni"></select>
  <label><input type="checkbox" id="fd-pass"> 合格だけ</label>
  <label title="増え方の速さ（年利）が傾きで比べられる"><input type="checkbox" id="fd-log" checked> 対数目盛</label>
  <input type="text" id="fd-q" placeholder="戦略名で絞り込み">
  並べ替え：<select id="fd-sort"><option value="cagr">年利</option><option value="rf">リカバリーファクター</option><option value="dd">最大DD（浅い順）</option><option value="sh">Sharpe</option><option value="tpf">PF</option><option value="h1">前半の年利</option><option value="h2">後半の年利</option><option value="x2">コスト2倍の年利</option></select>
  <span id="fd-count" class="mut"></span>
 </div>
 <div id="fd-detail"></div>
 <div class="tiles" id="fd-tiles"></div>
 <h3>組み合わせ（お金が遊ぶ時間を減らす）</h3>
 <p class="ex-note">合格した戦略のうち、分類（順張り・逆張り・売り…）が2種類以上になる2〜3本を、資金を等分して同時に動かした場合（途中で配分は戻さない）。リカバリーファクターの高い順。組み合わせも試した数に入るので、上位ほど偶然の要素が混ざります。</p>
 <div class="tiles" id="fd-combos"></div>
</section>
<section id="p-loop" class="ex-panel">
 <h3>見直しループ（改良の記録）</h3>
 <p class="ex-note">全戦略に同じ診断をかけて分かったこと（ノウハウ）から改良版を作り、1段目・2段目で判定した結果。各回の改良版は回す前に登録しています。
 改良を重ねるほど過去のデータに合わせ込む危険が増えるので、合格しても最後はフォワードテストで確かめます。ノウハウの一覧は docs/lessons.md。
 灰色＝1321、黄色＝TOPIX を全期間持ち続けた場合（資産の10%ずつ・最大10銘柄・空き資金は現金、対数目盛）。</p>
 <h4>エッジの台帳（どこで儲かり、誰が払っていて、それは普遍的か）</h4>
 <p class="ex-note">具体的な閾値（3%・25日線・8つ中5つ…）そのものに普遍性はなく、普遍的でありうるのは仕組みの方。詳しくは docs/edges.md。</p>
 <div id="lp-edges"></div>
 <h4>回ごとの記録</h4>
 <div id="lp-iters"></div>
 <div class="ex-filters">並べ替え：<select id="lp-sort"><option value="cagr_pct">年利</option><option value="sharpe">Sharpe</option><option value="max_dd_pct">最大DD（浅い順）</option><option value="pf_capital">PF</option><option value="expectancy_pct">1取引の期待値</option><option value="iter">回</option></select></div>
 <div class="tiles" id="lp-tiles"></div>
</section>
<section id="p-list" class="ex-panel">
 <p class="ex-note">「グラフ一覧」の絞り込みがそのまま効きます。列名を押すと並べ替え、左のチェックで損益の累計を重ねて比較。</p>
 <div class="ex-wrap"><table class="ex-table" id="ex-table"></table></div>
 <div class="ex-card"><h3>比較</h3><div id="ex-compare"></div></div>
</section>
<section id="p-season" class="ex-panel">
 <p class="ex-note">1321・TOPIXの月末値の前月比（直近10年）。各月は10年分しかないので、差の多くは偶然の範囲です。</p>
 <div class="ex-card" id="ex-season-avg"></div><div class="ex-card" id="ex-season-pos"></div>
</section>
<script type="application/json" id="ex-data">{blob}</script>
<script>{PAGE_JS}</script>"""


def export_strategy_explorer(output_dir: Path) -> Path | None:
    data = build_data()
    if not data["rows"]:
        return None
    directory = output_dir / "research"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "explorer.html"
    path.write_text(
        wrap_page(title="戦略エクスプローラー — SignalForge", subtitle="検証結果を絞り込み・並べ替え・比較する",
                  body=render_body(data), generated=data["generated"], nav_active="research", depth=1),
        encoding="utf-8",
    )
    return path
