# moNa2 在庫監視 & Discord 通知システム

BOOTH の以下2商品の在庫を **30秒間隔** で監視し、在庫が復活した瞬間に Discord へ通知するシステムです。

- **moNa2**（https://booth.pm/ja/items/6376654）— 全バリエーション
- **moNa2 木製ケース**（https://booth.pm/ja/items/7418837）— **カーリーメープル**のみ

Python 標準ライブラリのみで動作するため、追加パッケージのインストールは不要です。

## 主な機能

- **全バリエーション監視**: 現在の全6バリエーション（ホワイト / ブラック / グレー、トラボ部品・キーキャップなし各色）および今後追加されるバリエーションを自動監視
- **30秒間隔チェック**: GitHub Actions の5分おき cron ジョブ内で30秒間隔ポーリング（約4.5分間）を実行
- **重複通知の防止**: 前回の在庫状態を `state.json`（GitHub Actions Cache）に保存し、**売り切れ → 在庫あり** に変わったときだけ通知
- **ワンクリックテスト通知**: GitHub Actions の手動実行からテスト通知を送信可能
- **ローカル常駐実行にも対応**: PC 上でそのまま30秒監視ループを回すことも可能

---

## セットアップ手順（GitHub Actions）

### 1. Discord Webhook URL を作成
1. 通知を受け取りたい Discord サーバーのチャンネル設定（⚙️）を開く
2. **連携サービス** → **ウェブフック** → **新しいウェブフック** を作成
3. **ウェブフックURLをコピー** する

### 2. GitHub リポジトリを作成してプッシュ
このフォルダの中身を GitHub に新しいリポジトリとしてプッシュします。

> **⚠️ 重要（Public / Private リポジトリについて）**
> GitHub Actions の無料枠は **Public リポジトリなら無制限**、**Private リポジトリは月 2,000 分まで** です。
> 30秒監視ループを24時間常時稼働させると月約 40,000 分を消費するため、**Public リポジトリでの運用を推奨**します（Webhook URL は Secrets に保存するため外部には公開されません）。
> Private リポジトリで使う場合は、再販が近い時間帯だけ Actions を有効化してください。

### 3. GitHub Secrets に Webhook URL を登録
1. GitHub リポジトリの **Settings** → **Secrets and variables** → **Actions** を開く
2. **Secrets** タブの **New repository secret** をクリック
3. 以下を登録：
   - Name: `DISCORD_WEBHOOK_URL`
   - Secret: コピーした Discord Webhook URL

#### （任意）メンションや対象絞り込みの設定
**Variables** タブ（**New repository variable**）で以下を任意設定できます：
- `DISCORD_MENTION`: 通知時に付けたいメンション（例: `@everyone` や `<@あなたのユーザーID>`）
- `TARGET_VARIATIONS`: 特定のバリエーションだけに絞りたい場合にカンマ区切りで指定（例: `ブラック,グレー`）。未設定で全バリエーション監視。

### 4. テスト通知で動作確認
1. GitHub リポジトリの **Actions** タブを開く
2. 左メニューの **moNa2 Stock Monitor** を選択
3. **Run workflow** → **現在の在庫状況を Discord にテスト通知する** にチェックを入れて **Run workflow** をクリック
4. Discord に全バリエーションの現在の在庫一覧が届けばセットアップ完了です！

---

## ローカル PC（Mac）で直接動かす場合

再販告知の直前など、手元の PC から直接30秒間隔で監視したい場合は以下を実行します：

```bash
export DISCORD_WEBHOOK_URL="https://discord.com/api/webhooks/..."
# 任意: export DISCORD_MENTION="@everyone"

# テスト通知を1回送信
python3 monitor.py --test

# 30秒間隔で無期限に監視（Ctrl+C で停止）
python3 monitor.py --interval 30 --duration -1
```

## 注意事項

- GitHub Actions の `schedule`（cron）は GitHub 側の混雑状況によって数分の遅延が発生することがあります。
- BOOTH サーバーへの過度な負荷を避けるため、チェック間隔は10秒未満にならないよう制限しています（デフォルト30秒）。
