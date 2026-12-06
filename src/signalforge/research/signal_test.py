"""イザナミ形式の「資金を考えない」シグナル検証（事前登録 2026-12-05、結果を見る前に固定）。

やり方（イザナミの資金管理なし検証に合わせる）
- 条件を満たした銘柄は、資金・銘柄数の上限なしにすべて買う（1取引100万円の同額とみなす）。
- シグナルは当日終値まで、約定は翌営業日の始値（寄りでストップ張り付き＝高値=安値の日は見送り）。
- 同じ銘柄を持っている間は、その銘柄の新しいシグナルは無視する。
- 片道スリッページ 0.05%（基準）／0.10%（2倍）、手数料0円。
- 資産は「必要資金（同時に持った最大件数×100万円）＋損益の累計」。シャープレシオ・最大DD・年率はこの資産から出す
  （1取引の金額は常に100万円で複利にしない。イザナミの資金を考えない検証と同じ）。
- 期間 2016-12-01〜（直近10年。2026-12-05 変更）、前半〜2020-12-31／後半2021-01-01〜。

対象銘柄（国内普通株。月末の20日平均売買代金で決め、翌月末まで使う）
- U300   : 売買代金上位300（これまでの土台）
- U1000  : 上位1000
- Umid   : 上位301〜1000（中小型）
- Uliq   : 売買代金1億円以上すべて
- Uall   : 売買代金1000万円以上すべて（ほぼ全銘柄。イザナミの「全銘柄」に近い）
- Usmall : 1001位以下で売買代金1000万円以上（小型株。2026-12-05 追加）

戦略
- BNF   : 25日線乖離−20%以下で買い、終値が25日線以上になったら翌寄りで売り、最大10営業日
- BNF2  : 本人の手法に近づけた版（2026-12-05、事前登録）。乖離−15%以下（日経が200日線より下なら−25%以下）の翌日、
          前日終値の−2%に指値（同値未約定）、2日後の引けで売り。docs/strategy_counterparties.md・調査レポート参照
- BNF3  : BNF2 を「投げ売りが市場全体に広がった日」だけに絞った版（2026-12-05）。その日に条件を満たした銘柄が
          対象銘柄の3%以上の日だけ買う。BNF2 の取引を同時シグナル数で分けると、利益のほとんどがこうした日に集中し、
          1〜9銘柄しか出ない日（個別の悪材料の可能性が高い）は損益ゼロ〜マイナスだったため（データを見てから決めた条件なので要フォワード）
- LOW   : 月末に株価100円以上で最も安い5銘柄を買い、21営業日後の引けで売り
          ⚠ 株価データは分割調整後のため、後で分割する（＝値上がりした）銘柄が過去は安く見え、有利に偏る（2026-12-05 判明）
- VOTEk : 買いの下位シグナル8つのうち k 個以上が同時に出たら買い（k=3,4,5）。
          売りの下位シグナル4つのうち2つ以上（半分以上）が出たら翌寄りで売り、最大10営業日
  買いの下位シグナル: ①25日線乖離−10%以下 ②RSI(14)30以下 ③5日騰落率−10%以下 ④終値がボリンジャー−2σ以下
                     ⑤3日続落 ⑥出来高が20日平均の2倍以上 ⑦終値が200日線より上 ⑧当日の値幅の上側30%で引け
  売りの下位シグナル: ①終値が25日線以上 ②RSI(14)55以上 ③終値が5日線以上 ④3日騰落率+5%以上

順張り（DUKE。の新高値ブレイク投資を価格と出来高だけで再現。業績条件はデータがないので入れない）
- DUKE1 : 終値が過去250営業日の最高値を更新（昨年来高値に相当）
- DUKE2 : 終値が過去750営業日の最高値を更新（上場来高値の代わりに3年来高値）
- DUKE3 : DUKE1 かつ出来高が50日平均の1.5倍以上 かつ地合い良好（売買代金1億円以上の銘柄の半分以上が200日線より上）
  売り（DUKE共通）: 終値が買値から−10%以下（DUKE。の損切り上限）／終値が50日線を割る／三空（3日連続で前日高値より上に窓を開けて寄る）
                    のどれかで翌寄りに売り、最大250営業日
- TVOTEk: 順張りの下位シグナル8つのうち k 個以上で買い（k=4,5,6）。①250日高値更新 ②終値>25日線>75日線 ③出来高が20日平均の1.5倍以上
          ④20日騰落率+10%以上 ⑤当日の値幅の上側30%で引け ⑥地合い良好 ⑦RSI(14)60以上 ⑧前日高値より上に窓を開けて寄った
          売り: 終値が買値から−10%以下／終値が25日線を割る で翌寄り、最大60営業日
定番の売買ルール（追加・同じく事前登録）
- 逆張り RSI2  : RSI(2)10以下 かつ 終値>200日線。終値が5日線を上回ったら翌寄りで売り、最大10日（コナーズ）
- 逆張り PULL3 : 3日続落 かつ 終値>200日線。終値が5日線を上回ったら翌寄りで売り、最大10日
- 逆張り DROP7 : 1日で−7%以上下落。終値が5日線を上回ったら翌寄りで売り、最大5日
- 逆張り BBREV : 終値がボリンジャー−2σ以下。終値が20日線以上で翌寄りに売り、最大10日
- 順張り GC    : 25日線が75日線を上抜け。下抜けか−10%で翌寄りに売り、最大250日
- 順張り DON20 : 終値が直前20日の最高値を上抜け。直前10日の最安値割れか−10%で売り、最大250日（タートル）
- 順張り DON55 : 終値が直前55日の最高値を上抜け。直前20日の最安値割れか−10%で売り、最大250日
- 順張り MACD  : MACDがシグナルを上抜け かつ 終値>200日線。下抜けで売り、最大60日
- 順張り NR7   : 当日の値幅が7日で最小 かつ 終値>50日線。5日後の引けで売り
- 順張り VOLBRK: 出来高が20日平均の3倍以上・当日+5%以上・値幅の上側30%で引け。−10%か20日で売り
- 順張り MOM   : 月末に12−1か月騰落率の上位10銘柄を買い、21日後に売り
寄り引け（2026-12-05 追加。日足の始値・終値だけで売買が完結するもの）
- OCGAP3 : 前日終値より3%以上安く寄ったら寄りで買い、その日の引けで売り（寄り底狙い）
- OCGAP5 : 同じく5%以上安く寄ったとき
- COSTRONG: 当日+3%以上・値幅の上側10%で引け・出来高2倍以上 → 引けで買い、翌日の寄りで売り
  （2026-12-05 修正: ストップ高引け＝高値引けかつ+10%以上の日は引けで買えないので除く）
- COWEAK : 当日−5%以下・値幅の下側10%で引け → 引けで買い、翌日の寄りで売り
  ※寄りの値段を見てから寄りで買うことはできないので、OCGAP は「寄り前の気配で判断できた」とみなす近似。
分類: 逆張り＝BNF・VOTE3〜5・RSI2・PULL3・DROP7・BBREV、順張り＝DUKE1〜3・TVOTE4〜6・GC・DON20・DON55・MACD・NR7・VOLBRK・MOM、
その他＝LOW（低位株）

判定（すべて必要。2026-12-05 変更）: 前半・後半とも、スリッページ2倍で
①期待値>0 ②1321に対する超過期待値>0 ③TOPIXに対する超過期待値>0。
（1取引の金額が同じなので「取引PF>1」は「期待値>0」と同じ意味になり、条件から外した。PFは表示だけする）
超過期待値＝各取引の損益率 −「同じ日・同じタイミングで同額の1321（TOPIX）を持った場合の損益率」の平均。
（以前の基準「資産の日次シャープレシオが1321を上回る」は、元手の決め方で値が変わるのでやめた）
5つの対象銘柄×5戦略＝25通りすべてを報告する（良いものだけを選んで載せない）。
本検証は研究目的で、投資助言ではありません。
"""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd

SPLIT = pd.Timestamp("2021-01-01")
START = pd.Timestamp("2016-12-01")  # 2026-12-05 直近10年に変更（以前は 2015-07-09〜）
NOTIONAL = 1_000_000.0
UNIVERSES = ("U300", "U1000", "Umid", "Uliq", "Uall", "Usmall")
CLASSIC_REV = ("RSI2", "PULL3", "DROP7", "BBREV")
CLASSIC_TREND = ("GC", "DON20", "DON55", "MACD", "NR7", "VOLBRK", "MOM")
STRATEGIES = ("BNF", "VOTE3", "VOTE4", "VOTE5", "DUKE1", "DUKE2", "DUKE3", "TVOTE4", "TVOTE5", "TVOTE6", "LOW", *CLASSIC_REV, *CLASSIC_TREND)
OPEN_CLOSE = ("OCGAP3", "OCGAP5", "COSTRONG", "COWEAK")
STRATEGIES = (*STRATEGIES, *OPEN_CLOSE)
NEW_LONG = ("SIMPLEREV", "EXRIGHTS", "LOWVOL", "MREV", "PRICE52", "HIGHVOL", "BNF2", "BNF3")
SHORTS = ("S_STOPHIGH", "S_HICLOSE10", "S_TOPGAIN", "S_YORIZOKO", "S_OVERBOUGHT", "S_BREAKDOWN")
SHORT_UNIVERSES = ("U300", "U1000")
BORROW = 0.0115  # 制度信用の貸株料（年率）。逆日歩は入れない
STRATEGIES = (*STRATEGIES, *NEW_LONG, *SHORTS)
GROUPS = {"a": STRATEGIES[:11], "b1": CLASSIC_REV, "b2": CLASSIC_TREND[:4], "b3": CLASSIC_TREND[4:], "c": OPEN_CLOSE,
          "d": NEW_LONG, "s": SHORTS}
STYLE = {"BNF": "逆張り", "VOTE3": "逆張り", "VOTE4": "逆張り", "VOTE5": "逆張り", "DUKE1": "順張り", "DUKE2": "順張り",
         "DUKE3": "順張り", "TVOTE4": "順張り", "TVOTE5": "順張り", "TVOTE6": "順張り", "LOW": "その他",
         **dict.fromkeys(CLASSIC_REV, "逆張り"), **dict.fromkeys(CLASSIC_TREND, "順張り"),
         **dict.fromkeys(OPEN_CLOSE, "寄り引け"),
         "SIMPLEREV": "逆張り", "BNF2": "逆張り", "BNF3": "逆張り", "EXRIGHTS": "その他", "LOWVOL": "その他", "MREV": "逆張り", "PRICE52": "順張り", "HIGHVOL": "順張り",
         **dict.fromkeys(SHORTS, "売り")}
BUY_SIGNAL_NAMES = ("乖離−10%以下", "RSI30以下", "5日−10%以下", "BB−2σ以下", "3日続落", "出来高2倍", "200日線より上", "上側30%で引け")
SELL_SIGNAL_NAMES = ("25日線以上", "RSI55以上", "5日線以上", "3日+5%以上")


class Mats:
    """日付×銘柄の行列（float32）。"""

    def __init__(self, frames: dict[str, pd.DataFrame], cal: pd.DatetimeIndex):
        self.cal = cal
        self.tickers = sorted(frames)

        def mat(field: str) -> np.ndarray:
            return np.column_stack([frames[t][field].reindex(cal).to_numpy(dtype=np.float32) for t in self.tickers])

        self.o, self.h, self.l, self.c, self.v = (mat(f) for f in ("open", "high", "low", "close", "volume"))
        self.tv = mat("turnover_20")
        self.rf = np.ones(self.c.shape, dtype=np.float32)  # 生の株価＝調整後×rf（分割履歴を読むまで1）
        self.has_raw = False
        self._jump_bad = np.zeros(self.c.shape, dtype=bool)
        self.adjusted_jumps = self._fix_jumps()

    def apply_corporate_actions(self, actions: dict[str, Any]) -> int:
        """分割・併合と配当の履歴（scripts/fetch_corporate_actions.py の tickers）から、当時の株価に戻す係数 rf を作る（2026-12-05 追加）。
        研究用の日足（Yahoo の調整後終値）は、分割に加えて配当でも過去の株価が割り引かれている（例：8306 の2017年3月は
        実際 708円、データ上 492円）。配当は新しい順に、権利落ち前日の当時の株価 S＝調整後/F＋D から係数 1−D/S を戻し、
        分割は分割日より前の株価に分割比率を掛けて戻す。データの最終日より後の分割・配当は、そもそも調整に入っていないので使わない。
        _fix_jumps でつないだ段差と同じ日（±3営業日）の分割は、すでに rf に入っているので重ねない。使った分割の件数を返す。"""
        pos = {t: j for j, t in enumerate(self.tickers)}
        used = 0
        c = self.c
        for t, rec in actions.items():
            j = pos.get(t)
            if j is None:
                continue
            fin = np.where(np.isfinite(c[:, j]))[0]
            if not len(fin):
                continue
            last = int(fin[-1])
            # 配当（新しい順）
            divs = sorted(((int(self.cal.searchsorted(pd.Timestamp(d))), float(x)) for d, x in rec.get("dividends", [])),
                          reverse=True)
            for k, dv in divs:
                if k <= 0 or k > last or dv <= 0:
                    continue
                prev = fin[fin < k]
                if not len(prev):
                    continue
                s_prev = float(c[prev[-1], j]) * float(self.rf[prev[-1], j]) + dv  # rf には後の配当の分がもう入っている
                mk = 1.0 - dv / s_prev if s_prev > 0 else 1.0
                if not (0.5 < mk < 1.0):
                    continue
                self.rf[:k, j] /= np.float32(mk)
            # 分割・併合
            for d, ratio in rec.get("splits", []):
                if not ratio or ratio <= 0 or ratio == 1:
                    continue
                k = int(self.cal.searchsorted(pd.Timestamp(d)))
                if k <= 0 or k > last:
                    continue
                if self._jump_bad[max(0, k - 3):k + 4, j].any():
                    continue
                self.rf[:k, j] *= np.float32(ratio)
                used += 1
        self.has_raw = True
        return used

    def raw(self, x: np.ndarray) -> np.ndarray:
        """調整後の価格行列を、当時実際に取引されていた価格に戻す。"""
        return x * self.rf

    def _fix_jumps(self, thr: float = 0.45) -> int:
        """1日で±45%を超える終値の段差（東証の値幅制限では起こりえない＝未調整の分割・併合）を、
        その日の変化が0になるよう過去側の株価をつなぎ直す（2026-12-05 追加）。直した件数を返す。"""
        c = self.c
        prev = np.vstack([np.full((1, c.shape[1]), np.nan, dtype=np.float32), c[:-1]])
        # 欠損をまたぐ場合に備え、直前の有効な終値と比べる
        prev = pd.DataFrame(prev).ffill().to_numpy(dtype=np.float32)
        with np.errstate(invalid="ignore", divide="ignore"):
            r = c / prev
        bad = np.isfinite(r) & ((r > 1 + thr) | (r < 1 - thr))
        n = int(bad.sum())
        if not n:
            return 0
        factor = np.where(bad, r, 1.0).astype(np.float64)
        # その日より前の価格に、その日の段差の比率を掛ける（後ろから累積）
        cum = np.cumprod(factor[::-1], axis=0)[::-1]
        adj = np.vstack([cum[1:], np.ones((1, c.shape[1]))])
        self._jump_bad = bad
        with np.errstate(invalid="ignore", divide="ignore"):
            self.rf = (self.rf / adj).astype(np.float32)  # つなぐ前（＝当時）の株価に戻す係数
        for name in ("o", "h", "l", "c"):
            setattr(self, name, (getattr(self, name) * adj).astype(np.float32))
        with np.errstate(invalid="ignore", divide="ignore"):
            self.v = (self.v / adj).astype(np.float32)
        return n


def roll(x: np.ndarray, w: int, how: str = "mean", minp: int | None = None) -> np.ndarray:
    r = pd.DataFrame(x).rolling(w, min_periods=minp or w)
    return getattr(r, how)().to_numpy(dtype=np.float32)


def shift(x: np.ndarray, k: int) -> np.ndarray:
    out = np.full_like(x, np.nan)
    out[k:] = x[:-k]
    return out


def universe_masks(m: Mats) -> dict[str, np.ndarray]:
    """月末の売買代金で決めて、その日から翌月末まで使う（as-of、未来を見ない）。"""
    n = len(m.cal)
    per = m.cal.to_period("M")
    is_me = np.zeros(n, dtype=bool)
    is_me[:-1] = per[:-1] != per[1:]
    is_me[-1] = True
    out = {k: np.zeros(m.c.shape, dtype=bool) for k in UNIVERSES}
    cur = {k: np.zeros(m.c.shape[1], dtype=bool) for k in UNIVERSES}
    for i in range(n):
        if is_me[i]:
            tv = np.nan_to_num(m.tv[i], nan=0.0)
            order = np.argsort(-tv)
            rank = np.empty_like(order)
            rank[order] = np.arange(1, len(order) + 1)
            pos = tv > 0
            cur["U300"] = pos & (rank <= 300)
            cur["U1000"] = pos & (rank <= 1000)
            cur["Umid"] = pos & (rank > 300) & (rank <= 1000)
            cur["Uliq"] = tv >= 1e8
            cur["Uall"] = tv >= 1e7
            cur["Usmall"] = (tv >= 1e7) & (rank > 1000)
        for k in UNIVERSES:
            out[k][i] = cur[k]
    return out


def rsi(c: np.ndarray, w: int = 14) -> np.ndarray:
    d = np.diff(c, axis=0, prepend=np.nan)
    up = pd.DataFrame(np.where(d > 0, d, 0.0)).ewm(alpha=1 / w, adjust=False, min_periods=w).mean().to_numpy()
    dn = pd.DataFrame(np.where(d < 0, -d, 0.0)).ewm(alpha=1 / w, adjust=False, min_periods=w).mean().to_numpy()
    with np.errstate(divide="ignore", invalid="ignore"):
        return (100 - 100 / (1 + up / dn)).astype(np.float32)


def sub_signals(m: Mats) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(買いの下位シグナル数 0〜8, 売りの下位シグナル数 0〜4, 25日線)。"""
    c, h, l, v = m.c, m.h, m.l, m.v
    sma25 = roll(c, 25)
    sma5 = roll(c, 5)
    sma200 = roll(c, 200, minp=150)
    sd20 = roll(c, 20, "std")
    sma20 = roll(c, 20)
    r = rsi(c)
    vavg = shift(roll(v, 20), 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        down = c < shift(c, 1)
        buys = [
            c / sma25 - 1 <= -0.10,
            r <= 30,
            c / shift(c, 5) - 1 <= -0.10,
            c <= sma20 - 2 * sd20,
            down & shift(down.astype(np.float32), 1).astype(bool) & shift(down.astype(np.float32), 2).astype(bool),
            v >= 2 * vavg,
            c > sma200,
            (h > l) & ((c - l) / (h - l) >= 0.7),
        ]
        sells = [c >= sma25, r >= 55, c >= sma5, c / shift(c, 3) - 1 >= 0.05]
    bv = np.zeros(c.shape, dtype=np.int8)
    for b in buys:
        bv += np.nan_to_num(b, nan=0).astype(np.int8)
    sv = np.zeros(c.shape, dtype=np.int8)
    for s in sells:
        sv += np.nan_to_num(s, nan=0).astype(np.int8)
    return bv, sv, sma25


class Trend:
    """順張り用の特徴量。"""

    def __init__(self, m: Mats, liquid: np.ndarray):
        c, o, h, l, v = m.c, m.o, m.h, m.l, m.v
        with np.errstate(invalid="ignore", divide="ignore"):
            prev_max250 = shift(roll(c, 250, "max", minp=200), 1)
            prev_max750 = shift(roll(c, 750, "max", minp=600), 1)
            self.high250 = np.nan_to_num(c > prev_max250, nan=0).astype(bool)
            self.high750 = np.nan_to_num(c > prev_max750, nan=0).astype(bool)
            self.sma25 = roll(c, 25)
            self.sma50 = roll(c, 50)
            sma75 = roll(c, 75)
            sma200 = roll(c, 200, minp=150)
            vol50 = np.nan_to_num(v >= 1.5 * shift(roll(v, 50), 1), nan=0).astype(bool)
            above = np.where(liquid & np.isfinite(sma200), c > sma200, np.nan)
            share = np.nanmean(above, axis=1)
            self.breadth = (np.nan_to_num(share, nan=0.0) >= 0.5)[:, None]
            gap = np.nan_to_num(o > shift(h, 1), nan=0).astype(bool)
            self.gap = gap
            g1 = shift(gap.astype(np.float32), 1) > 0
            g2 = shift(gap.astype(np.float32), 2) > 0
            self.sanku = gap & g1 & g2
            self.duke3 = self.high250 & vol50 & self.breadth
            votes = [
                self.high250,
                np.nan_to_num((c > self.sma25) & (self.sma25 > sma75), nan=0).astype(bool),
                np.nan_to_num(v >= 1.5 * shift(roll(v, 20), 1), nan=0).astype(bool),
                np.nan_to_num(c / shift(c, 20) - 1 >= 0.10, nan=0).astype(bool),
                np.nan_to_num((h > l) & ((c - l) / (h - l) >= 0.7), nan=0).astype(bool),
                np.broadcast_to(self.breadth, c.shape),
                np.nan_to_num(rsi(c) >= 60, nan=0).astype(bool),
                gap,
            ]
            tv = np.zeros(c.shape, dtype=np.int8)
            for x in votes:
                tv += x.astype(np.int8)
            self.votes = tv
            self.duke_exit = np.nan_to_num(c < self.sma50, nan=0).astype(bool) | self.sanku
            self.tvote_exit = np.nan_to_num(c < self.sma25, nan=0).astype(bool)


def entries_for(strategy: str, m: Mats, mask: np.ndarray, bv: np.ndarray, sma25: np.ndarray, tr: Trend | None = None) -> np.ndarray:
    c = m.c
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy == "DUKE1":
            e = tr.high250
        elif strategy == "DUKE2":
            e = tr.high750
        elif strategy == "DUKE3":
            e = tr.duke3
        elif strategy.startswith("TVOTE"):
            e = tr.votes >= int(strategy[5:])
        elif strategy == "BNF":
            e = c / sma25 - 1 <= -0.20
        elif strategy == "LOW":
            per = m.cal.to_period("M")
            is_me = np.zeros(len(m.cal), dtype=bool)
            is_me[:-1] = per[:-1] != per[1:]
            e = np.zeros(c.shape, dtype=bool)
            for i in np.where(is_me)[0]:
                rc = c[i] * m.rf[i]  # 当時の株価で選ぶ（分割履歴がなければ調整後のまま）
                row = np.where(mask[i] & (rc >= 100), rc, np.inf)
                k = np.argsort(row)[:5]
                k = k[np.isfinite(row[k])]
                e[i, k] = True
            return e & ~glitch(m)
        elif strategy.startswith("VOTE"):
            e = bv >= int(strategy[4:])
        else:
            raise ValueError(strategy)
    return np.nan_to_num(e, nan=0).astype(bool) & mask & ~glitch(m)


def glitch(m: Mats) -> np.ndarray:
    """直近25営業日に1日で±45%以上動いた銘柄（未調整の分割・併合の疑い）。フォワード口座と同じ除外。"""
    with np.errstate(invalid="ignore", divide="ignore"):
        big = np.nan_to_num(np.abs(m.c / shift(m.c, 1) - 1) >= 0.45, nan=0).astype(np.float32)
    return roll(big, 25, "max", minp=1) > 0


def exits_for(strategy: str, m: Mats, sv: np.ndarray, sma25: np.ndarray, tr: Trend | None = None) -> tuple[np.ndarray | None, int, float | None]:
    """(終値で判定して翌寄りで売るフラグ, 最大保有日数, 損切り率)。"""
    if strategy.startswith("DUKE"):
        return tr.duke_exit, 250, 0.10
    if strategy.startswith("TVOTE"):
        return tr.tvote_exit, 60, 0.10
    if strategy == "BNF":
        with np.errstate(invalid="ignore"):
            return np.nan_to_num(m.c >= sma25, nan=0).astype(bool), 10, None
    if strategy == "LOW":
        return None, 21, None
    return sv >= 2, 10, None


def run_signals(m: Mats, entries: np.ndarray, exit_flag: np.ndarray | None, max_hold: int, *, start_i: int,
                slippage: float, stop: float | None = None, direction: int = 1,
                borrow: float = 0.0, limit: np.ndarray | None = None,
                entry_at_close: bool = False) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """全シグナルを同額で売買。返り値: 取引一覧、日次損益（1取引＝1として、買値に対する値動きの合計）、日次の保有件数。
    entry_at_close=True ならシグナル日の引けで買う（ストップ高引けは除く）。"""
    o, h, l, c = m.o, m.h, m.l, m.c
    lu_mat = limit_up_close(m) if entry_at_close else None
    n, k = c.shape
    sret = np.zeros(n)
    cnt = np.zeros(n)
    trades: list[dict[str, Any]] = []
    for j in range(k):
        days = np.where(entries[start_i:, j])[0] + start_i
        if len(days) == 0:
            continue
        busy_until = -1
        for t in days:
            e = t + 1
            if e >= n or t <= busy_until:
                continue
            if entry_at_close:  # シグナル日の引けで買う（引け成）。ストップ高で引けた日は買えない
                cx = c[t, j]
                if not (math.isfinite(cx) and cx > 0) or (lu_mat is not None and lu_mat[t, j]):
                    continue
                px0, base = float(cx), t
            else:
                op = o[e, j]
                if not (math.isfinite(op) and op > 0) or (h[e, j] > 0 and h[e, j] == l[e, j]):
                    continue
                if limit is not None:  # 指値（シグナル日に決めた値段）。寄りが指値以下なら寄りで、日中に指値を下回れば指値で（同値未約定）
                    lim = float(limit[t, j])
                    if not math.isfinite(lim):
                        continue
                    if op <= lim:
                        px0 = float(op)
                    elif l[e, j] < lim:
                        px0 = lim
                    else:
                        continue
                else:
                    px0 = float(op)
                base = e
            entry = px0 * (1 + direction * slippage)
            prev = entry
            last = entry
            d = e
            exit_px = None
            exit_d = e
            while d < n:
                px = c[d, j]
                if math.isfinite(px):
                    sret[d] += direction * (px - prev) / entry
                    cnt[d] += 1
                    prev = last = float(px)
                if d - base >= max_hold or (not math.isfinite(px) and d - base >= max_hold + 5):
                    exit_px, exit_d, exit_at = last * (1 - direction * slippage), d, "close"
                    sret[d] += -slippage * last / entry if math.isfinite(px) else 0.0
                    break
                stopped = stop is not None and math.isfinite(px) and direction * (px - entry) <= -stop * entry
                if (stopped or (exit_flag is not None and math.isfinite(px) and exit_flag[d, j])) and d + 1 < n:
                    nx = o[d + 1, j]
                    nx = float(nx) if math.isfinite(nx) and nx > 0 else last
                    exit_px, exit_d, exit_at = nx * (1 - direction * slippage), d + 1, "open"
                    sret[d + 1] += direction * (exit_px - prev) / entry
                    cnt[d + 1] += 1
                    break
                d += 1
            if exit_px is None:  # 期間末で保有中
                continue
            busy_until = exit_d
            fee = borrow * (exit_d - base + 1) / 245 if direction < 0 else 0.0
            sret[exit_d] -= fee
            r = direction * (exit_px / entry - 1) - fee
            trades.append({"ticker_i": j, "entry_i": base, "exit_i": exit_d, "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL,
                           "entry_at": "close" if entry_at_close else "open", "exit_at": exit_at, "dir": direction})
    return trades, sret, cnt


def pnl_curve(m: Mats, sret: np.ndarray, cnt: np.ndarray, start_i: int) -> tuple[pd.Series, float]:
    """イザナミの資金を考えない検証と同じく、1取引100万円で全部買ったときの資産。
    元手は「同時に持った最大件数×100万円」（必要資金）とし、そこに損益を足していく。"""
    need = float(max(1.0, cnt[start_i:].max())) * NOTIONAL
    eq = need + np.cumsum(sret[start_i:] * NOTIONAL)
    return pd.Series(eq, index=m.cal[start_i:]), need


def half_stats(trades: list[dict[str, Any]], cal: pd.DatetimeIndex) -> dict[str, Any]:
    out = {}
    for name, sel in (("all", lambda d: True), ("h1", lambda d: d < SPLIT), ("h2", lambda d: d >= SPLIT)):
        rs = np.array([t["ret"] for t in trades if sel(cal[t["exit_i"]])])
        if len(rs) == 0:
            out[name] = {"trades": 0}
            continue
        w, lo = rs[rs >= 0], rs[rs < 0]
        out[name] = {
            "trades": len(rs),
            "win_rate": round(float(len(w) / len(rs)), 4),
            "avg_win_pct": round(float(w.mean()), 4) if len(w) else None,
            "avg_loss_pct": round(float(lo.mean()), 4) if len(lo) else None,
            "expectancy_pct": round(float(rs.mean()), 5),
            "profit_factor": round(float(w.sum() / -lo.sum()), 3) if len(lo) and lo.sum() < 0 else None,
        }
        for bk, label in (("bret_n", "excess_nikkei"), ("bret_t", "excess_topix")):
            ex = [t["ret"] - t[bk] for t in trades if bk in t and t[bk] is not None and sel(cal[t["exit_i"]])]
            if ex:
                out[name][f"{label}_pct"] = round(float(np.mean(ex)), 5)
                out[name][f"{label}_win_rate"] = round(float(np.mean(np.asarray(ex) > 0)), 4)
    return out


def _b(x: np.ndarray) -> np.ndarray:
    return np.nan_to_num(x, nan=0).astype(bool)


def _month_end_top(m: Mats, mask: np.ndarray, score: np.ndarray, k: int) -> np.ndarray:
    per = m.cal.to_period("M")
    is_me = np.zeros(len(m.cal), dtype=bool)
    is_me[:-1] = per[:-1] != per[1:]
    e = np.zeros(m.c.shape, dtype=bool)
    for i in np.where(is_me)[0]:
        row = np.where(mask[i], score[i], -np.inf)
        top = np.argsort(-np.nan_to_num(row, nan=-np.inf))[:k]
        top = top[np.isfinite(row[top])]
        e[i, top] = True
    return e


def classic(strategy: str, m: Mats, mask: np.ndarray) -> tuple[np.ndarray, np.ndarray | None, int, float | None]:
    """定番ルールの (買いシグナル, 売りフラグ, 最大保有日数, 損切り率)。"""
    c, h, l, v = m.c, m.h, m.l, m.v
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy in ("RSI2", "PULL3", "DROP7"):
            sma200 = roll(c, 200, minp=150)
            exit_ = _b(c > roll(c, 5))
            if strategy == "RSI2":
                e = _b((rsi(c, 2) <= 10) & (c > sma200))
                hold = 10
            elif strategy == "PULL3":
                dn = _b(c < shift(c, 1))
                e = dn & _b(shift(dn.astype(np.float32), 1)) & _b(shift(dn.astype(np.float32), 2)) & _b(c > sma200)
                hold = 10
            else:
                e = _b(c / shift(c, 1) - 1 <= -0.07)
                hold = 5
            return e & mask & ~glitch(m), exit_, hold, None
        if strategy == "BBREV":
            sma20 = roll(c, 20)
            e = _b(c <= sma20 - 2 * roll(c, 20, "std"))
            return e & mask & ~glitch(m), _b(c >= sma20), 10, None
        if strategy == "GC":
            s25, s75 = roll(c, 25), roll(c, 75)
            up = _b(s25 > s75)
            e = up & ~_b(shift(up.astype(np.float32), 1))
            return e & mask & ~glitch(m), ~up, 250, 0.10
        if strategy in ("DON20", "DON55"):
            n_in, n_out = (20, 10) if strategy == "DON20" else (55, 20)
            e = _b(c > shift(roll(c, n_in, "max"), 1))
            x = _b(c < shift(roll(c, n_out, "min"), 1))
            return e & mask & ~glitch(m), x, 250, 0.10
        if strategy == "MACD":
            fast = pd.DataFrame(c).ewm(span=12, adjust=False).mean().to_numpy()
            slow = pd.DataFrame(c).ewm(span=26, adjust=False).mean().to_numpy()
            macd = fast - slow
            sig = pd.DataFrame(macd).ewm(span=9, adjust=False).mean().to_numpy()
            above = _b(macd > sig)
            e = above & ~_b(shift(above.astype(np.float32), 1)) & _b(c > roll(c, 200, minp=150))
            return e & mask & ~glitch(m), ~above, 60, None
        if strategy == "NR7":
            rng = (h - l).astype(np.float32)
            e = _b(rng <= roll(rng, 7, "min")) & _b(rng > 0) & _b(c > roll(c, 50))
            return e & mask & ~glitch(m), None, 5, None
        if strategy == "VOLBRK":
            e = _b(v >= 3 * shift(roll(v, 20), 1)) & _b(c / shift(c, 1) - 1 >= 0.05) & _b((h > l) & ((c - l) / (h - l) >= 0.7))
            return e & mask & ~glitch(m), None, 20, 0.10
        if strategy == "MOM":
            score = shift(c, 21) / shift(c, 250) - 1
            return _month_end_top(m, mask, score, 10) & ~glitch(m), None, 21, None
    raise ValueError(strategy)


def run_open_close(strategy: str, m: Mats, mask: np.ndarray, *, start_i: int, slippage: float) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """寄り引けの1日売買。返り値は run_signals と同じ形。"""
    o, h, l, c, v = m.o, m.h, m.l, m.c, m.v
    n = len(m.cal)
    pc = shift(c, 1)
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy in ("OCGAP3", "OCGAP5"):
            thr = 0.97 if strategy == "OCGAP3" else 0.95
            # 判断は前日終値で決まる対象銘柄と、当日の寄り値
            sig = _b(o <= pc * thr) & shift(mask.astype(np.float32), 1).astype(bool) & _b(h > l) & ~glitch(m)
            ent_px, ex_px, lag = o, c, 0
            timing = ("open", "close")
        else:
            pos = (c - l) / (h - l)
            r1 = c / pc - 1
            if strategy == "COSTRONG":
                sig = _b((r1 >= 0.03) & (pos >= 0.9) & (v >= 2 * shift(roll(v, 20), 1))) & ~limit_up_close(m)
            else:
                sig = _b((r1 <= -0.05) & (pos <= 0.1))
            sig = sig & mask & _b(h > l) & ~glitch(m)
            ent_px, ex_px, lag = c, np.vstack([o[1:], np.full((1, o.shape[1]), np.nan, dtype=np.float32)]), 1
            timing = ("close", "open")
    sret = np.zeros(n)
    cnt = np.zeros(n)
    trades: list[dict[str, Any]] = []
    rows, cols = np.where(sig[start_i:])
    rows = rows + start_i
    for i, j in zip(rows, cols, strict=True):
        a, b = ent_px[i, j], ex_px[i, j]
        if not (math.isfinite(a) and math.isfinite(b) and a > 0 and b > 0) or i + lag >= n:
            continue
        ent = float(a) * (1 + slippage)
        ex = float(b) * (1 - slippage)
        r = ex / ent - 1
        sret[i + lag] += r
        cnt[i + lag] += 1
        trades.append({"ticker_i": int(j), "entry_i": int(i), "exit_i": int(i + lag), "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL,
                       "entry_at": timing[0], "exit_at": timing[1]})
    trades.sort(key=lambda t: (t["exit_i"], t["ticker_i"]))
    return trades, sret, cnt


# --- ロバスト性チェック用：条件をずらせる版（基本設定は上の戦略と同じ結果になる） ---
BNF_GRID = [(k, h, s) for k in (0.15, 0.20, 0.25, 0.30) for h in (5, 10, 20) for s in (10, 25)]
BNF_BASE = (0.20, 10, 25)
DUKE_GRID = [(w, st_, e) for w in (250, 500, 750, 1000) for st_ in (0.08, 0.10, 0.15) for e in (25, 50, 75)]
DUKE_BASE = (750, 0.10, 50)
CO_GRID = [(r, p, vm) for r in (0.02, 0.03, 0.04) for p in (0.8, 0.9, 0.95) for vm in (1.5, 2.0, 3.0)]
CO_BASE = (0.03, 0.9, 2.0)


def bnf_param(m: Mats, mask: np.ndarray, params: tuple) -> tuple[np.ndarray, np.ndarray, int, None]:
    kairi, hold, sma_w = params
    sma25 = roll(m.c, 25)
    with np.errstate(invalid="ignore", divide="ignore"):
        e = _b(m.c / sma25 - 1 <= -kairi) & mask & ~glitch(m)
        x = _b(m.c >= (sma25 if sma_w == 25 else roll(m.c, sma_w)))
    return e, x, hold, None


def duke_param(m: Mats, mask: np.ndarray, params: tuple) -> tuple[np.ndarray, np.ndarray, int, float]:
    window, stop, exit_w = params
    c, o, h = m.c, m.o, m.h
    with np.errstate(invalid="ignore", divide="ignore"):
        e = _b(c > shift(roll(c, window, "max", minp=int(window * 0.8)), 1)) & mask & ~glitch(m)
        gap = _b(o > shift(h, 1))
        sanku = gap & _b(shift(gap.astype(np.float32), 1)) & _b(shift(gap.astype(np.float32), 2))
        x = _b(c < roll(c, exit_w)) | sanku
    return e, x, 250, stop


# 東証の制限値幅（基準値段 → 値幅）。https://www.jpx.co.jp/equities/trading/domestic/06.html
LIMIT_TABLE = ((100, 30), (200, 50), (500, 80), (700, 100), (1000, 150), (1500, 300), (2000, 400), (3000, 500),
               (5000, 700), (7000, 1000), (10000, 1500), (15000, 3000), (20000, 4000), (30000, 5000), (50000, 7000),
               (70000, 10000), (100000, 15000), (150000, 30000), (200000, 40000), (300000, 50000), (500000, 70000),
               (700000, 100000), (1000000, 150000))


def limit_width(base: np.ndarray) -> np.ndarray:
    """基準値段（当時の株価）に対する制限値幅（円）。"""
    edges = np.array([b for b, _ in LIMIT_TABLE], dtype=np.float64)
    widths = np.array([w for _, w in LIMIT_TABLE] + [300000], dtype=np.float64)
    return widths[np.searchsorted(edges, np.nan_to_num(base, nan=0.0), side="right")]


def limit_up_close(m: Mats) -> np.ndarray:
    """ストップ高で引けた日（引けでは買えない）。
    分割履歴があれば、前日終値（当日の株数単位）に東証の制限値幅を足した値段以上で引けた日。
    なければ代わりに「高値引けかつ+10%以上」（制限値幅はおおむね株価の14〜30%なので控えめ）。"""
    with np.errstate(invalid="ignore", divide="ignore"):
        if not m.has_raw:
            return _b((m.c >= m.h) & (m.c / shift(m.c, 1) - 1 >= 0.10))
        base = shift(m.c, 1) * m.rf  # 前日終値を当日の株数単位の当時の株価で
        up = base + limit_width(base)
        rc = m.c * m.rf
        return _b(np.isfinite(base) & (rc >= up - 0.001 * up))


def high_close_10(m: Mats) -> np.ndarray:
    """高値引けかつ+10%以上（分割履歴がないときの代用の定義。比較用に残す）。"""
    with np.errstate(invalid="ignore", divide="ignore"):
        return _b((m.c >= m.h) & (m.c / shift(m.c, 1) - 1 >= 0.10))


def co_mask(m: Mats, mask: np.ndarray, params: tuple) -> np.ndarray:
    r_thr, pos_thr, vm = params
    c, h, l, v = m.c, m.h, m.l, m.v
    with np.errstate(invalid="ignore", divide="ignore"):
        pos = (c - l) / (h - l)
        sig = _b((c / shift(c, 1) - 1 >= r_thr) & (pos >= pos_thr) & (v >= vm * shift(roll(v, 20), 1)))
    return sig & mask & _b(h > l) & ~glitch(m) & ~limit_up_close(m)


def run_close_to_open(m: Mats, sig: np.ndarray, *, start_i: int, slippage: float) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """引けで買って翌日の寄りで売る（COSTRONG と同じ約定）。"""
    o, c = m.o, m.c
    n = len(m.cal)
    sret, cnt = np.zeros(n), np.zeros(n)
    trades: list[dict[str, Any]] = []
    rows, cols = np.where(sig[start_i:-1])
    for i, j in zip(rows + start_i, cols, strict=True):
        a, b = c[i, j], o[i + 1, j]
        if not (math.isfinite(a) and math.isfinite(b) and a > 0 and b > 0):
            continue
        r = float(b) * (1 - slippage) / (float(a) * (1 + slippage)) - 1
        sret[i + 1] += r
        cnt[i + 1] += 1
        trades.append({"ticker_i": int(j), "entry_i": int(i), "exit_i": int(i + 1), "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL})
    return trades, sret, cnt


# --- 資金ありの検証（300万円・最大5銘柄・100株単位）：資金を考えない検証で合格したものを、1321と同じ物差しで比べる ---
CAPITAL = 3_000_000.0
LOT = 100


def run_capital(m: Mats, entries: np.ndarray, score: np.ndarray, exit_flag: np.ndarray | None, max_hold: int, *,
                start_i: int, slippage: float, stop: float | None = None, max_pos: int = 5, pos_pct: float = 0.2,
                exclude: set[int] | None = None, sweep: np.ndarray | None = None,
                sweep_slippage: float = 0.0002, lot: int = LOT, adv_cap: float | None = None,
                limit: np.ndarray | None = None, max_new: int | None = None,
                hedge: np.ndarray | None = None, entry_at_close: bool = False,
                sweep_oc: tuple[np.ndarray, np.ndarray] | None = None) -> tuple[pd.Series, list[dict[str, Any]]]:
    """翌寄りで買う戦略を資金ありで売買。候補が多い日は score の高い順。
    lot=1 で単元未満株（S株・かぶミニの寄付注文）として1株単位で買う。
    limit（シグナル日×銘柄の指値）を渡すと、寄りが指値以下なら寄りで、日中に指値を下回れば指値で買う（同値未約定）。
    max_new は1日に新しく買う銘柄数の上限。hedge（指数の日次リターン）を渡すと、前日の保有額と同じ額の指数を売っているものとする。
    sweep（日次リターン）を渡すと、使っていない現金をその資産（例: TOPIX ETF）で持ったものとする。
    entry_at_close=True なら、翌日の寄りではなくシグナル日の引けで買う（ストップ高引けは除く）。
    sweep_oc（その資産の始値・終値、m.cal にそろえたもの）を渡すと、使っていない現金をその資産で持ち、寄りで売り買いしたものとして
    前日終値→当日始値と当日始値→終値に分けて評価する（2026-12-06 追加）。sweep は終値→終値で評価するため、寄りで株に乗り換えた分も
    その日の窓（ギャップ）を避けたことになり、暴落の朝に買う戦略では成績が良く出すぎる。"""
    if sweep is not None and sweep_oc is not None:
        raise ValueError("sweep と sweep_oc は同時に使えない")
    lu_mat = limit_up_close(m) if entry_at_close else None
    sw = sweep_slippage if (sweep is not None or sweep_oc is not None) else 0.0
    o, h, l, c = m.o, m.h, m.l, m.c
    n = len(m.cal)
    exclude = exclude or set()
    cash = CAPITAL
    pos: dict[int, dict[str, Any]] = {}
    last = np.full(c.shape[1], np.nan)
    pending: list[int] = []
    exit_next: set[int] = set()
    eq = np.full(n, np.nan)
    trades: list[dict[str, Any]] = []

    def mark(i: int) -> float:
        tot = cash
        for j, p in pos.items():
            px = c[i, j]
            if math.isfinite(px):
                last[j] = px
            tot += p["sh"] * (last[j] if math.isfinite(last[j]) else p["entry"])
        return tot

    def close(j: int, px: float, i: int) -> None:
        nonlocal cash
        p = pos.pop(j)
        proceeds = p["sh"] * px * (1 - slippage)
        cash += proceeds * (1 - sw)
        trades.append({"ticker_i": j, "entry_i": p["i"], "exit_i": i, "pnl": proceeds - p["cost"], "cost": p["cost"],
                       "ret": proceeds / p["cost"] - 1})

    for i in range(start_i, n):
        if sweep_oc is not None and i > start_i:  # 前日終値→当日始値（寄りの売り買いの前）
            so, sc = float(sweep_oc[0][i]), float(sweep_oc[1][i - 1])
            if math.isfinite(so) and math.isfinite(sc) and sc > 0:
                cash *= so / sc
        for j in list(exit_next):
            if j in pos:
                px = o[i, j] if math.isfinite(o[i, j]) and o[i, j] > 0 else last[j]
                close(j, float(px), i)
        exit_next.clear()
        if hedge is not None and i > start_i and pos and math.isfinite(hedge[i]):
            cash -= (mark(i - 1) - cash) * float(hedge[i])  # 前日の保有額ぶん指数を売っている
        if pending:
            eq_open = mark(i - 1)
            added = 0
            for j in pending:
                if len(pos) >= max_pos or j in pos or (max_new is not None and added >= max_new):
                    continue
                op = o[i, j]
                if not (math.isfinite(op) and op > 0) or (h[i, j] > 0 and h[i, j] == l[i, j]):
                    continue
                if limit is not None:
                    lim = float(limit[i - 1, j])
                    if not math.isfinite(lim):
                        continue
                    if op <= lim:
                        px0 = float(op)
                    elif l[i, j] < lim:
                        px0 = lim
                    else:
                        continue
                    op = px0
                fill = float(op) * (1 + slippage)
                f = float(m.rf[i, j]) if lot > 1 else 1.0  # 単元の判定は当時の株価で（分割履歴がなければ1）
                budget = min(cash / (1 + sw), eq_open * pos_pct)
                if adv_cap is not None:
                    tv = m.tv[i - 1, j]
                    budget = min(budget, float(tv) * adv_cap if math.isfinite(tv) else 0.0)
                units = int(budget // (fill * f * lot)) * lot
                if units < lot:
                    continue
                sh = units * f  # 調整後の株数に直す
                added += 1
                cash -= sh * fill * (1 + sw)
                pos[j] = {"sh": sh, "entry": fill, "cost": sh * fill, "i": i}
            pending = []
        if sweep_oc is not None and i > start_i:  # 当日始値→終値（引けで売った代金はこの後に入るので含めない）
            so, sc = float(sweep_oc[0][i]), float(sweep_oc[1][i])
            if math.isfinite(so) and math.isfinite(sc) and so > 0:
                cash *= sc / so
        for j in list(pos):
            p = pos[j]
            px = c[i, j]
            age = i - p["i"]
            if not math.isfinite(px):
                if age >= max_hold + 5:
                    close(j, float(last[j]) if math.isfinite(last[j]) else p["entry"], i)
                continue
            if age >= max_hold:
                close(j, float(px), i)
            elif (stop is not None and px <= p["entry"] * (1 - stop)) or (exit_flag is not None and exit_flag[i, j]):
                exit_next.add(j)
        if sweep is not None and i > start_i and math.isfinite(sweep[i]):
            cash *= 1.0 + sweep[i]
        eq[i] = mark(i)
        free = max_pos - len(pos) + len(exit_next)
        if free <= 0 or i + 1 >= n:
            continue
        cand = np.where(entries[i])[0]
        if len(cand):
            cand = [j for j in cand[np.argsort(-np.nan_to_num(score[i, cand], nan=-np.inf))] if j not in pos and j not in exclude]
            if entry_at_close:  # その日の引けで買う（引け成）。売る予定の銘柄の分の枠は使わない
                eq_now = mark(i)
                added = 0
                for j in cand:
                    if len(pos) >= max_pos or (max_new is not None and added >= max_new):
                        break
                    cx = c[i, j]
                    if not (math.isfinite(cx) and cx > 0) or lu_mat[i, j]:
                        continue
                    fill = float(cx) * (1 + slippage)
                    f = float(m.rf[i, j]) if lot > 1 else 1.0
                    budget = min(cash / (1 + sw), eq_now * pos_pct)
                    if adv_cap is not None:
                        tv = m.tv[i, j]
                        budget = min(budget, float(tv) * adv_cap if math.isfinite(tv) else 0.0)
                    units = int(budget // (fill * f * lot)) * lot
                    if units < lot:
                        continue
                    sh = units * f
                    cash -= sh * fill * (1 + sw)
                    pos[j] = {"sh": sh, "entry": fill, "cost": sh * fill, "i": i}
                    added += 1
                eq[i] = mark(i)
            else:
                pending = cand[: free * 3]
    return pd.Series(eq[start_i:], index=m.cal[start_i:]).dropna(), trades


def kairi_thresholds(m: Mats, qs: tuple[float, ...], window: int = 500, minp: int = 250,
                     sectors: dict[str, str] | None = None) -> dict[float, np.ndarray]:
    """25日線乖離率の「その銘柄（または業種）の過去の分布」でのパーセンタイル（2026-12-06、BNF の銘柄・業種ごとの基準）。
    毎月末に、直近 window 日（その日まで）の乖離率から各パーセンタイルを計算し、翌月の判定に使う（先読みなし）。
    sectors（銘柄→業種）を渡すと、業種の全銘柄の乖離率をまとめた分布で計算する。返り値: {q: 日付×銘柄の閾値}。"""
    with np.errstate(invalid="ignore", divide="ignore"):
        kairi = (m.c / roll(m.c, 25) - 1).astype(np.float32)
    n, k = kairi.shape
    per = m.cal.to_period("M")
    month_end = [i for i in range(n - 1) if per[i] != per[i + 1]]
    out = {q: np.full((n, k), np.nan, dtype=np.float32) for q in qs}
    groups = None
    if sectors is not None:
        names = sorted({sectors.get(t, "") for t in m.tickers})
        groups = {g: np.array([j for j, t in enumerate(m.tickers) if sectors.get(t, "") == g]) for g in names}
    for a, me in enumerate(month_end):
        lo = max(0, me + 1 - window)
        blk = kairi[lo:me + 1]
        nxt = month_end[a + 1] + 1 if a + 1 < len(month_end) else n
        if groups is None:
            ok = np.isfinite(blk).sum(axis=0) >= minp
            with np.errstate(all="ignore"):
                vals = np.nanpercentile(blk, [q * 100 for q in qs], axis=0)
            for qi, q in enumerate(qs):
                out[q][me + 1:nxt] = np.where(ok, vals[qi], np.nan)
        else:
            for _g, idx in groups.items():
                if not len(idx):
                    continue
                pool = blk[:, idx].ravel()
                pool = pool[np.isfinite(pool)]
                if len(pool) < minp:
                    continue
                vals = np.percentile(pool, [q * 100 for q in qs])
                for qi, q in enumerate(qs):
                    out[q][me + 1:nxt, idx] = vals[qi]
    return out


def run_capital_multi(m: Mats, specs: list[dict[str, Any]], *, start_i: int, slippage: float, max_pos: int = 10,
                      pos_pct: float = 0.10, lot: int = 1, adv_cap: float | None = 0.01) -> tuple[pd.Series, list[dict[str, Any]]]:
    """複数の戦略を1つの口座で回す（2026-12-06）。資産の pos_pct ずつ・最大 max_pos 銘柄を戦略同士で取り合う。
    specs の各要素: entries, exit_flag, hold, stop, limit（任意）, close（引け買いか）, score（候補の順位）, priority（小さいほど優先）。
    同じ銘柄は1つしか持たない。売りは、その銘柄を買った戦略のルールで行う。"""
    o, h, l, c = m.o, m.h, m.l, m.c
    n = len(m.cal)
    lu_mat = limit_up_close(m)
    cash = float(CAPITAL)
    pos: dict[int, dict[str, Any]] = {}
    last = np.full(c.shape[1], np.nan)
    pending: list[tuple[int, int]] = []  # (spec番号, 銘柄)
    exit_next: set[int] = set()
    eq = np.full(n, np.nan)
    trades: list[dict[str, Any]] = []

    def mark(i: int) -> float:
        tot = cash
        for j, p in pos.items():
            px = c[i, j]
            if math.isfinite(px):
                last[j] = px
            tot += p["sh"] * (last[j] if math.isfinite(last[j]) else p["entry"])
        return tot

    def close_pos(j: int, px: float, i: int) -> None:
        nonlocal cash
        p = pos.pop(j)
        proceeds = p["sh"] * px * (1 - slippage)
        cash += proceeds
        trades.append({"ticker_i": j, "entry_i": p["i"], "exit_i": i, "pnl": proceeds - p["cost"], "cost": p["cost"],
                       "ret": proceeds / p["cost"] - 1, "spec": p["k"]})

    def buy(k: int, j: int, i: int, px0: float, eq_ref: float) -> bool:
        nonlocal cash
        fill = px0 * (1 + slippage)
        budget = min(cash, eq_ref * pos_pct)
        if adv_cap is not None:
            tv = m.tv[i - 1 if not specs[k].get("close") else i, j]
            budget = min(budget, float(tv) * adv_cap if math.isfinite(tv) else 0.0)
        f = float(m.rf[i, j]) if lot > 1 else 1.0
        units = int(budget // (fill * f * lot)) * lot
        if units < lot:
            return False
        sh = units * f
        cash -= sh * fill
        pos[j] = {"sh": sh, "entry": fill, "cost": sh * fill, "i": i, "k": k}
        return True

    order = sorted(range(len(specs)), key=lambda k: specs[k].get("priority", 0))
    for i in range(start_i, n):
        for j in list(exit_next):
            if j in pos:
                px = o[i, j] if math.isfinite(o[i, j]) and o[i, j] > 0 else last[j]
                close_pos(j, float(px), i)
        exit_next.clear()
        if pending:  # 翌日の寄り（または指値）で買う分
            eq_open = mark(i - 1)
            for k, j in pending:
                if len(pos) >= max_pos or j in pos:
                    continue
                op = o[i, j]
                if not (math.isfinite(op) and op > 0) or (h[i, j] > 0 and h[i, j] == l[i, j]):
                    continue
                lim_m = specs[k].get("limit")
                px0 = float(op)
                if lim_m is not None:
                    lim = float(lim_m[i - 1, j])
                    if not math.isfinite(lim):
                        continue
                    if op <= lim:
                        px0 = float(op)
                    elif l[i, j] < lim:
                        px0 = lim
                    else:
                        continue
                buy(k, j, i, px0, eq_open)
            pending = []
        for j in list(pos):
            p = pos[j]
            sp = specs[p["k"]]
            px = c[i, j]
            age = i - p["i"]
            if not math.isfinite(px):
                if age >= sp["hold"] + 5:
                    close_pos(j, float(last[j]) if math.isfinite(last[j]) else p["entry"], i)
                continue
            if age >= sp["hold"]:
                close_pos(j, float(px), i)
            elif (sp.get("stop") is not None and px <= p["entry"] * (1 - sp["stop"])) or (
                    sp.get("exit_flag") is not None and sp["exit_flag"][i, j]):
                exit_next.add(j)
        eq[i] = mark(i)
        if i + 1 >= n:
            continue
        free = max_pos - len(pos) + len(exit_next)
        if free <= 0:
            continue
        eq_now = eq[i]
        for k in order:  # 優先順位の高い戦略から
            sp = specs[k]
            cand = np.where(sp["entries"][i])[0]
            if not len(cand):
                continue
            sc = sp["score"][i, cand]
            cand = [j for j in cand[np.argsort(-np.nan_to_num(sc, nan=-np.inf))] if j not in pos]
            if sp.get("close"):
                for j in cand:
                    if len(pos) >= max_pos:
                        break
                    cx = c[i, j]
                    if not (math.isfinite(cx) and cx > 0) or lu_mat[i, j]:
                        continue
                    buy(k, j, i, float(cx), eq_now)
            else:
                taken = {jj for _, jj in pending}
                pending += [(k, j) for j in cand if j not in taken][: max(0, free * 3)]
        eq[i] = mark(i)
    return pd.Series(eq[start_i:], index=m.cal[start_i:]).dropna(), trades


def run_capital_overnight(m: Mats, sig: np.ndarray, score: np.ndarray, *, start_i: int, slippage: float,
                          max_pos: int = 5, pos_pct: float = 0.2, exclude: set[int] | None = None) -> tuple[pd.Series, list[dict[str, Any]]]:
    """引けで買って翌寄りで売る戦略を資金ありで売買。候補が多い日は score の高い順に最大5銘柄。"""
    o, c = m.o, m.c
    n = len(m.cal)
    exclude = exclude or set()
    cash = CAPITAL
    eq = np.full(n, np.nan)
    trades: list[dict[str, Any]] = []
    for i in range(start_i, n):
        eq[i] = cash
        if i + 1 >= n:
            break
        cand = np.where(sig[i])[0]
        if not len(cand):
            continue
        cand = [j for j in cand[np.argsort(-np.nan_to_num(score[i, cand], nan=-np.inf))] if j not in exclude][:max_pos]
        pnl_total = 0.0
        for j in cand:
            a, b = c[i, j], o[i + 1, j]
            if not (math.isfinite(a) and math.isfinite(b) and a > 0 and b > 0):
                continue
            fill = float(a) * (1 + slippage)
            sh = int(cash * pos_pct // (fill * LOT)) * LOT
            if sh < LOT:
                continue
            proceeds = sh * float(b) * (1 - slippage)
            pnl = proceeds - sh * fill
            pnl_total += pnl
            trades.append({"ticker_i": int(j), "entry_i": i, "exit_i": i + 1, "pnl": pnl, "cost": sh * fill, "ret": proceeds / (sh * fill) - 1})
        cash += pnl_total
    return pd.Series(eq[start_i:], index=m.cal[start_i:]).dropna(), trades


# --- 指数との比較（2026-12-05 追加）：同じ日に同じ金額で指数（1321 / TOPIX）を持った場合と比べる ---
def bench_arrays(m: Mats, df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """指数ETFの始値・終値を m.cal にそろえる（無い日は前の値で埋める）。"""
    o = df["open"].reindex(m.cal).ffill().to_numpy(dtype=float)
    c = df["close"].reindex(m.cal).ffill().to_numpy(dtype=float)
    return o, c


def attach_bench(trades: list[dict[str, Any]], io: np.ndarray, ic: np.ndarray, key: str, *, daily: bool = True) -> np.ndarray | None:
    """各取引に、同じタイミングで同額の指数を持った場合の損益率（trades[key]）を付ける。
    daily=True なら日次損益（1取引＝1、買値に対する値動き）も返す。"""
    n = len(ic)
    if not trades:
        return np.zeros(n) if daily else None
    e = np.array([t["entry_i"] for t in trades])
    x = np.array([t["exit_i"] for t in trades])
    e_open = np.array([t.get("entry_at", "open") == "open" for t in trades])
    x_close = np.array([t.get("exit_at", "close") == "close" for t in trades])
    px_in = np.where(e_open, io[e], ic[e])
    px_out = np.where(x_close, ic[x], io[x])
    ok = np.isfinite(px_in) & np.isfinite(px_out) & (px_in > 0)
    r = np.where(ok, px_out / np.where(ok, px_in, 1.0) - 1, np.nan)
    for t, v in zip(trades, r, strict=True):
        t[key] = None if not np.isfinite(v) else float(v)
    if not daily:
        return None
    w = np.where(ok, 1.0 / np.where(ok, px_in, 1.0), 0.0)
    out = np.zeros(n)
    dc = np.zeros(n)
    dc[1:] = np.diff(ic)
    # 引けから引けの値動きを足す区間：始まり＝寄りで買えば e+1、引けで買えば e+1。終わり＝引けで売れば x、寄りで売れば x-1
    start = e + 1
    end = np.where(x_close, x, x - 1)
    act = np.zeros(n + 1)
    valid = end >= start
    np.add.at(act, start[valid], w[valid])
    np.add.at(act, end[valid] + 1, -w[valid])
    out += dc * np.cumsum(act)[:n]
    # 寄りで買った日の寄り→引け
    np.add.at(out, e[e_open], (w * (ic[e] - io[e]))[e_open])
    # 寄りで売った日の前日引け→寄り
    xo = ~x_close
    prev_c = ic[np.maximum(x - 1, 0)]
    np.add.at(out, x[xo], (w * (io[x] - prev_c))[xo])
    return np.nan_to_num(out)



# --- 追加の戦略（2026-12-05 事前登録。調査で集めたアイデア）---------------------------------------------
# 買い
# - SIMPLEREV: イザナミのサンプル「シンプル逆張り」。3日続落・当日陰線・株価120〜6000円・売買代金20億円未満。
#              月〜木の翌日は寄りだけ有効の指値（終値×98%、寄りが指値以下なら寄りで約定）。
#              金曜は騰落レシオ(25日)>100のときだけ、翌日の終日有効の指値（終値×92%、安値が届けば約定）。翌々日の寄りで売り
# - EXRIGHTS : 3月・9月の権利付き最終日の4営業日前の引けで買い、権利付き最終日の引けで売り（対象銘柄すべて）
# - LOWVOL   : 月末に60日ボラティリティが最も低い10銘柄を買い、21営業日
# - MREV     : 月末に直近21日の騰落率が最も低い10銘柄を買い、21営業日（月単位の逆張り）
# - PRICE52  : 月末に「終値÷250日高値」が最も高い10銘柄を買い、21営業日
# - HIGHVOL  : 出来高が直前50日の最大を超えた日の翌寄りで買い、20営業日
# 売り（対象は上位300・上位1000のみ。貸株料 年1.15%を保有日数分差し引く。逆日歩は入れない）
# - S_STOPHIGH  : ストップ高引け（東証の制限値幅。分割履歴がなければ高値引け・+10%以上で代用）の翌日、寄りで売り引けで買い戻し
# - S_HICLOSE10 : 高値引けかつ+10%以上の翌日、寄りで売り引けで買い戻し（旧 S_STOPHIGH の定義。比較用）
# - S_TOPGAIN   : 当日の上昇率上位5銘柄を、翌日の寄りで売り引けで買い戻し
# - S_YORIZOKO  : 寄り底（始値=安値）で+10%以上の大陽線の翌日、寄りで売り引けで買い戻し
# - S_OVERBOUGHT: 25日線乖離+20%以上で翌寄りに売り、終値が25日線以下で翌寄りに買い戻し、最大10日（BNF型の逆）
# - S_BREAKDOWN : 終値が直前20日の最安値を割ったら翌寄りに売り、直前10日の最高値超えか+10%で買い戻し、最大60日
# 売りの判定: 前後半とも、コスト2倍・貸株料込みで期待値>0（指数との比較はしない）


def _adr25(m: Mats, base: np.ndarray) -> np.ndarray:
    with np.errstate(invalid="ignore"):
        up = np.nan_to_num((m.c > shift(m.c, 1)) & base, nan=0).sum(1).astype(float)
        dn = np.nan_to_num((m.c < shift(m.c, 1)) & base, nan=0).sum(1).astype(float)
    a = pd.Series(up).rolling(25).sum()
    d = pd.Series(dn).rolling(25).sum()
    return (a / d.replace(0, np.nan) * 100).to_numpy()


def run_simple_rev(m: Mats, mask: np.ndarray, base: np.ndarray, *, start_i: int, slippage: float) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    o, l, c = m.o, m.l, m.c
    n = len(m.cal)
    with np.errstate(invalid="ignore", divide="ignore"):
        dn = _b(c < shift(c, 1))
        sig = dn & _b(shift(dn.astype(np.float32), 1)) & _b(shift(dn.astype(np.float32), 2)) & _b(c < o) \
            & _b((c >= 120) & (c <= 6000)) & _b(m.tv < 2e9) & mask & ~glitch(m)
    adr = _adr25(m, base)
    wd = np.array([d.weekday() for d in m.cal])
    sret, cnt = np.zeros(n), np.zeros(n)
    trades: list[dict[str, Any]] = []
    rows, cols = np.where(sig[start_i:n - 2])
    for t, j in zip(rows + start_i, cols, strict=True):
        e, x = t + 1, t + 2
        op, lo, ox = o[e, j], l[e, j], o[x, j]
        if not (math.isfinite(op) and math.isfinite(ox) and op > 0):
            continue
        if wd[t] <= 3:
            lim = c[t, j] * 0.98
            if op > lim:
                continue
            fill = float(op)
        elif wd[t] == 4 and math.isfinite(adr[t]) and adr[t] > 100:
            lim = c[t, j] * 0.92
            if not (math.isfinite(lo) and lo <= lim):
                continue
            fill = float(min(op, lim))
        else:
            continue
        ent = fill * (1 + slippage)
        r = float(ox) * (1 - slippage) / ent - 1
        ce = c[e, j]
        if math.isfinite(ce):
            sret[e] += (ce - ent) / ent
            sret[x] += (float(ox) * (1 - slippage) - ce) / ent
        else:
            sret[x] += r
        cnt[e] += 1
        trades.append({"ticker_i": int(j), "entry_i": int(e), "exit_i": int(x), "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL,
                       "entry_at": "open", "exit_at": "open"})
    return trades, sret, cnt


def run_close_to_close(m: Mats, sig: np.ndarray, hold_of, *, start_i: int, slippage: float) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """シグナル日の引けで買い、hold_of(t) 営業日後の引けで売る。"""
    c = m.c
    n = len(m.cal)
    sret, cnt = np.zeros(n), np.zeros(n)
    trades: list[dict[str, Any]] = []
    rows, cols = np.where(sig[start_i:])
    for t, j in zip(rows + start_i, cols, strict=True):
        x = t + hold_of(t)
        if x >= n:
            continue
        a, b = c[t, j], c[x, j]
        if not (math.isfinite(a) and math.isfinite(b) and a > 0):
            continue
        ent = float(a) * (1 + slippage)
        prev = ent
        for d in range(t + 1, x + 1):
            px = c[d, j]
            if math.isfinite(px):
                sret[d] += (px - prev) / ent
                cnt[d] += 1
                prev = float(px)
        sret[x] -= slippage * prev / ent
        r = float(b) * (1 - slippage) / ent - 1
        trades.append({"ticker_i": int(j), "entry_i": int(t), "exit_i": int(x), "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL,
                       "entry_at": "close", "exit_at": "close"})
    return trades, sret, cnt


def run_next_day_intraday(m: Mats, sig: np.ndarray, *, start_i: int, slippage: float, direction: int = -1,
                          borrow: float = BORROW) -> tuple[list[dict[str, Any]], np.ndarray, np.ndarray]:
    """シグナル日の翌日、寄りで売り（買い）引けで買い戻す（売る）。"""
    o, h, l, c = m.o, m.h, m.l, m.c
    n = len(m.cal)
    sret, cnt = np.zeros(n), np.zeros(n)
    trades: list[dict[str, Any]] = []
    rows, cols = np.where(sig[start_i:n - 1])
    for t, j in zip(rows + start_i, cols, strict=True):
        e = t + 1
        a, b = o[e, j], c[e, j]
        if not (math.isfinite(a) and math.isfinite(b) and a > 0) or (h[e, j] > 0 and h[e, j] == l[e, j]):
            continue
        ent = float(a) * (1 + direction * slippage)
        ex = float(b) * (1 - direction * slippage)
        fee = borrow / 245 if direction < 0 else 0.0
        r = direction * (ex / ent - 1) - fee
        sret[e] += r
        cnt[e] += 1
        trades.append({"ticker_i": int(j), "entry_i": int(e), "exit_i": int(e), "ret": r, "pnl": r * NOTIONAL, "cost": NOTIONAL,
                       "entry_at": "open", "exit_at": "close", "dir": direction})
    return trades, sret, cnt


INTRADAY_SHORTS = ("S_STOPHIGH", "S_HICLOSE10", "S_TOPGAIN", "S_YORIZOKO")


def short_intraday_sig(strategy: str, m: Mats, mask: np.ndarray) -> np.ndarray:
    """当日決済の空売り（翌日寄りで売り・引けで買い戻し）のシグナル日。"""
    o, l, c = m.o, m.l, m.c
    if strategy == "S_STOPHIGH":
        return limit_up_close(m) & mask & ~glitch(m)
    if strategy == "S_HICLOSE10":
        return high_close_10(m) & mask & ~glitch(m)
    if strategy == "S_TOPGAIN":
        r1 = c / shift(c, 1) - 1
        row = np.where(mask, r1, -np.inf)
        k = np.argsort(-np.nan_to_num(row, nan=-np.inf), axis=1)[:, :5]
        sig = np.zeros(c.shape, dtype=bool)
        np.put_along_axis(sig, k, True, axis=1)
        return sig & mask & np.isfinite(row) & ~glitch(m)
    if strategy == "S_YORIZOKO":
        return _b((o <= l) & (c / shift(c, 1) - 1 >= 0.10)) & mask & ~glitch(m)
    raise ValueError(strategy)


def oc_gap_sig(strategy: str, m: Mats, mask: np.ndarray) -> np.ndarray:
    """OCGAP3/5：前日終値より3%/5%以上安く寄った日（その日の寄りで買い・引けで売り）。run_open_close と同じ条件。"""
    pc = shift(m.c, 1)
    thr = 0.97 if strategy == "OCGAP3" else 0.95
    with np.errstate(invalid="ignore", divide="ignore"):
        return _b(m.o <= pc * thr) & shift(mask.astype(np.float32), 1).astype(bool) & _b(m.h > m.l) & ~glitch(m)


def run_overlay_intraday(m: Mats, sig: np.ndarray, score: np.ndarray, base_ret: np.ndarray, *, start_i: int,
                         slippage: float, max_pos: int = 5, pos_pct: float = 0.10,
                         borrow: float = BORROW, direction: int = -1, adv_cap: float | None = None) -> tuple[pd.Series, list[dict[str, Any]]]:
    """資金は全額インデックス（base_ret の日次リターン）で持ち、それを担保に
    シグナル翌日だけ寄りで空売り・引けで買い戻す（1銘柄＝前日の資産×pos_pct、最大 max_pos 銘柄、1株単位）。
    当日中に決済するので持ち越しはなく、インデックスの保有は崩さない（信用取引の代用有価証券を想定）。"""
    o, h, l, c = m.o, m.h, m.l, m.c
    n = len(m.cal)
    eq = np.full(n, np.nan)
    trades: list[dict[str, Any]] = []
    cur = float(CAPITAL)
    for i in range(start_i, n):
        prev = cur
        cur = prev * (1.0 + float(base_ret[i]))
        if i - 1 >= start_i:
            cand = np.where(sig[i - 1])[0]
            if len(cand):
                cand = cand[np.argsort(-score[i - 1, cand])]
                used = 0
                for j in cand:
                    if used >= max_pos:
                        break
                    a, b = o[i, j], c[i, j]
                    if not (math.isfinite(a) and math.isfinite(b) and a > 0) or (h[i, j] > 0 and h[i, j] == l[i, j]):
                        continue
                    ent = float(a) * (1 + direction * slippage)  # 不利な側に約定（売りは安く・買いは高く）
                    budget = prev * pos_pct
                    if adv_cap is not None:  # 1回の注文は前日までの20日平均売買代金×adv_cap まで
                        tv = m.tv[i - 1, j]
                        budget = min(budget, float(tv) * adv_cap if math.isfinite(tv) else 0.0)
                    sh = int(budget // ent)
                    if sh < 1:
                        continue
                    ex = float(b) * (1 - direction * slippage)
                    fee = sh * ent * borrow / 245 if direction < 0 else 0.0
                    pnl = direction * sh * (ex - ent) - fee
                    cur += pnl
                    used += 1
                    trades.append({"ticker_i": int(j), "entry_i": i, "exit_i": i, "pnl": pnl, "ret": pnl / (sh * ent)})
        eq[i] = cur
    return pd.Series(eq[start_i:], index=m.cal[start_i:]), trades


def exrights_mask(m: Mats, mask: np.ndarray) -> tuple[np.ndarray, dict[int, int]]:
    """3月・9月の権利付き最終日の4営業日前を True にする。保有日数（4）も返す。"""
    per = m.cal.to_period("M")
    sig = np.zeros(m.c.shape, dtype=bool)
    hold = {}
    t2 = pd.Timestamp("2019-07-16")  # 受渡しが T+2 に短縮された日
    for i in range(len(m.cal) - 1):
        if per[i] != per[i + 1] and m.cal[i].month in (3, 9):
            last_cum = i - (2 if m.cal[i] >= t2 else 3) + 1  # 月末から数えて2（3）営業日前が権利付き最終日
            t = last_cum - 4
            if t > 0:
                sig[t] = mask[t] & np.isfinite(m.c[t])
                hold[t] = 4
    return sig & ~glitch(m), hold


BNF2_BASE = (0.15, 0.02, 2, True)  # 事前登録（2026-12-05）：乖離15%・指値−2%・2日・地合いで閾値を深く
BNF3_BREADTH = 0.03  # その日に条件を満たした銘柄が対象銘柄の3%以上


def bnf2(m: Mats, mask: np.ndarray, k: float = 0.15, x: float = 0.02, hold: int = 2, adaptive: bool = True,
         breadth: float | None = None):
    """BNF 本人の手法に近づけた版（調査レポート 2026-12-05）。返り値: (シグナル日, 指値, 保有日数)。
    - 入口：25日線乖離が −k 以下（adaptive なら、日経（1321）が200日線より下の日は −(k+0.10) 以下）の翌日、
      前日終値×(1−x) に指値（寄りがそれ以下なら寄りで、日中に指値を下回れば指値で。同値未約定）。
    - 出口：買った日から hold 営業日後の引け（25日線の回復は待たない。本人は1〜3日の短期で利確）。"""
    c = m.c
    with np.errstate(invalid="ignore", divide="ignore"):
        kairi = c / roll(c, 25) - 1
        thr = np.full(len(m.cal), k, dtype=np.float32)
        if adaptive and getattr(m, "bench_c", None) is not None:
            b = pd.Series(m.bench_c)
            bear = (b < b.rolling(200, min_periods=150).mean()).to_numpy()
            thr = np.where(bear, k + 0.10, k).astype(np.float32)
        sig = _b(kairi <= -thr[:, None]) & mask & ~glitch(m)
        if breadth is not None:  # 投げ売りが市場全体に広がった日だけ（個別の悪材料での下げを避ける）
            share = sig.sum(axis=1) / np.maximum(1, mask.sum(axis=1))
            sig &= (share >= breadth)[:, None]
    return sig, (c * (1 - x)).astype(np.float32), hold


def new_rule(strategy: str, m: Mats, mask: np.ndarray, base: np.ndarray, *, start_i: int, slippage: float):
    """追加戦略をまとめて回す。返り値は run_signals と同じ形。"""
    c, v = m.c, m.v
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy in ("BNF2", "BNF3"):
            sig, lim, hold = bnf2(m, mask, *BNF2_BASE, breadth=BNF3_BREADTH if strategy == "BNF3" else None)
            return run_signals(m, sig, None, hold, start_i=start_i, slippage=slippage, limit=lim)
        if strategy == "SIMPLEREV":
            return run_simple_rev(m, mask, base, start_i=start_i, slippage=slippage)
        if strategy == "EXRIGHTS":
            sig, hold = exrights_mask(m, mask)
            return run_close_to_close(m, sig, lambda t: hold.get(t, 4), start_i=start_i, slippage=slippage)
        if strategy in ("LOWVOL", "MREV", "PRICE52"):
            r1 = c / shift(c, 1) - 1
            if strategy == "LOWVOL":
                score = -roll(r1, 60, "std")
            elif strategy == "MREV":
                score = -(c / shift(c, 21) - 1)
            else:
                score = c / roll(c, 250, "max", minp=200)
            ent = _month_end_top(m, mask, score, 10) & ~glitch(m)
            return run_signals(m, ent, None, 21, start_i=start_i, slippage=slippage)
        if strategy == "HIGHVOL":
            ent = _b(v > shift(roll(v, 50, "max"), 1)) & mask & ~glitch(m)
            return run_signals(m, ent, None, 20, start_i=start_i, slippage=slippage)
        if strategy in INTRADAY_SHORTS:
            return run_next_day_intraday(m, short_intraday_sig(strategy, m, mask), start_i=start_i, slippage=slippage)
        if strategy == "S_OVERBOUGHT":
            sma25 = roll(c, 25)
            ent = _b(c / sma25 - 1 >= 0.20) & mask & ~glitch(m)
            return run_signals(m, ent, _b(c <= sma25), 10, start_i=start_i, slippage=slippage, direction=-1, borrow=BORROW)
        if strategy == "S_BREAKDOWN":
            ent = _b(c < shift(roll(c, 20, "min"), 1)) & mask & ~glitch(m)
            x = _b(c > shift(roll(c, 10, "max"), 1))
            return run_signals(m, ent, x, 60, start_i=start_i, slippage=slippage, stop=0.10, direction=-1, borrow=BORROW)
    raise ValueError(strategy)



def entry_spec(strategy: str, m: Mats, mask: np.ndarray, ctx: dict[str, Any]) -> dict[str, Any] | None:
    """翌寄りで買う戦略の (買いシグナル, 売りフラグ, 最大保有日数, 損切り)。資金ありの検証で使う。それ以外は None。"""
    if strategy in CLASSIC_REV + CLASSIC_TREND:
        e, x, hold, stop = classic(strategy, m, mask)
        return {"entries": e, "exit_flag": x, "hold": hold, "stop": stop}
    if strategy in STRATEGIES[:11]:
        if "bv" not in ctx:
            ctx["bv"], ctx["sv"], ctx["sma25"] = sub_signals(m)
            ctx["tr"] = Trend(m, ctx["liquid"])
        e = entries_for(strategy, m, mask, ctx["bv"], ctx["sma25"], ctx["tr"])
        x, hold, stop = exits_for(strategy, m, ctx["sv"], ctx["sma25"], ctx["tr"])
        return {"entries": e, "exit_flag": x, "hold": hold, "stop": stop}
    c, v = m.c, m.v
    with np.errstate(invalid="ignore", divide="ignore"):
        if strategy in ("LOWVOL", "MREV", "PRICE52"):
            r1 = c / shift(c, 1) - 1
            score = -roll(r1, 60, "std") if strategy == "LOWVOL" else (-(c / shift(c, 21) - 1) if strategy == "MREV" else c / roll(c, 250, "max", minp=200))
            return {"entries": _month_end_top(m, mask, score, 10) & ~glitch(m), "exit_flag": None, "hold": 21, "stop": None}
        if strategy == "HIGHVOL":
            return {"entries": _b(v > shift(roll(v, 50, "max"), 1)) & mask & ~glitch(m), "exit_flag": None, "hold": 20, "stop": None}
        if strategy in ("BNF2", "BNF3"):
            sig, lim, hold = bnf2(m, mask, *BNF2_BASE, breadth=BNF3_BREADTH if strategy == "BNF3" else None)
            return {"entries": sig, "exit_flag": None, "hold": hold, "stop": None, "limit": lim}
    return None
