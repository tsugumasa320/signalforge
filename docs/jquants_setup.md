# J-Quants の使い方（SignalForge）

信用残ベースの戦略（`credit_balance_contrarian` など）用です。

## 1. 登録

1. [J-Quants API](https://jpx-jquants.com/) でユーザー登録（**Free プラン**可）
2. ダッシュボード **Settings → API Key** でキーを発行

## 2. キーを環境に設定

```bash
export JQUANTS_API_KEY='あなたのAPIキー'
```

またはリポジトリ直下の `.env`（gitignore 済み）:

```
JQUANTS_API_KEY=あなたのAPIキー
```

## 3. 接続確認

```bash
cd /Users/tsugumasayutani/Documents/GitHub/signalforge
uv run signalforge alt-data jquants-test
```

## 4. 決算日（Free プランで可）

`JQUANTS_API_KEY` があるとき `--earnings` は **J-Quants 決算カレンダー** を使います。
取得結果は `data/alt/earnings/` にキャッシュされ、trend-screen と `ai score` / `ai daily` の event 因子が参照します（キーが無くても既存キャッシュや yfinance 取得分があれば動く）。

```bash
uv run signalforge alt-data fetch --earnings --limit 50
uv run signalforge alt-data fetch --earnings   # 全銘柄（時間がかかります）
```

## 5. 信用残（有料プラン）

`/v2/markets/margin-interest` は **Free では 403** になることがあります。  
その場合 `credit_balance_contrarian` の本データ BT にはプランアップが必要です。

```bash
uv run signalforge alt-data fetch --jquants-credit --limit 20
```

保存先: `data/alt/credit_margin/{ticker}.json`

## 6. 再バックテスト

```bash
uv run signalforge alt-data invalidate-experiments
uv run signalforge experiments run --ignore-schedule --workers 8
```

詳細: [alt_data.md](./alt_data.md)

## 7. プランと取れる期間（2026-12-06 に公式ページと手元のキーで確認）

手元のキーは Free プラン。`/fins/summary` も `/equities/bars/daily` も **2024-09-13〜2026-09-13** しか返さない（それより前は HTTP 400 「Your subscription covers the following dates」）。
財務サマリーには純資産（`Eq`）・1株純資産（`BPS`）があるので、期間さえあれば PBR を作れる。

| プラン | 月額（税込） | 過去データ | このリポジトリで効くもの |
|---|---|---|---|
| Free | 0円 | 直近12週間を除く2年 | 今の状態 |
| Light | 1,650円 | 5年 | TOPIX四本値。5年だと2021年以降だけになり、バリューが強かった時期しか見られない |
| Standard | 3,300円 | 10年 | 財務サマリー10年（PBR・自己資本比率）、信用取引残高・空売り残高、指数 |
| Premium | 16,500円 | 20年 | 財務諸表（BS/PL/CF、ゾンビ判定の利払い）、配当金データ |

- API の上限は Free 5件/分、Standard 120件/分。財務サマリーを日付ごとに10年分（約2,450営業日）取るなら、Standard で20分ほど。
- いつでも解約でき、請求期間の終わりまで使える（日割りの返金はない）。
- 規約（公式 FAQ）：取得したデータそのものを閲覧できる形で配布するのは禁止。分析結果を継続して第三者に配信することも禁止。GitHub Pages に載せるのは、J-Quants の値を含まない結果に限る。
- 上場廃止銘柄が含まれるかは、公式ページに書かれていない。
