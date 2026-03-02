# 🏛️ SYMPOSION（シンポシオン）

> 多角議論型・思考深化システム — 7人のAIエージェントによる円卓会議

## 構成ファイル

| ファイル | 役割 |
|---|---|
| `symposion_core.py` | メインエンジン（検索→議論→評価→ループ制御） |
| `agents_config.py` | 7エージェントのプロンプト・キャラクター定義 |
| `discord_sender.py` | Discord Webhook送信（2000文字自動分割対応） |
| `requirements.txt` | 依存ライブラリ |
| `.env.example` | 環境変数テンプレート |

---

## セットアップ

### 1. リポジトリをクローン（またはGitHub同期）

```bash
git clone https://github.com/your-repo/SYMPOSION.git
cd SYMPOSION
```

### 2. Python仮想環境を作成

```bash
python3 -m venv .venv
source .venv/bin/activate
```

### 3. 依存ライブラリをインストール

```bash
pip install -r requirements.txt
```

### 4. 環境変数を設定

```bash
cp .env.example .env
# .envを編集してAPIキーを記入
```

**必要なAPIキー:**

| 変数名 | 取得先 |
|---|---|
| `TAVILY_API_KEY` | [tavily.com](https://tavily.com) |
| `GROQ_API_KEY` | [console.groq.com](https://console.groq.com) |
| `DISCORD_WEBHOOK_URL` | Discordサーバー設定 → 連携サービス → Webhook |

---

## 使い方

### 基本実行

```bash
python symposion_core.py --topic "GLP-1受容体作動薬の外科手術への影響"
```

### dry-run（Discord送信なし・コンソール確認）

```bash
python symposion_core.py --topic "アキレス腱断裂の最新手術法" --dry-run
```

---

## 処理フロー

```
[テーマ入力]
    ↓
[1. Tavily検索] ← search_depth="advanced"
    ↓
[2. 6エージェント発言生成] ← Groq (llama-3.3-70b-versatile)
    ↓
[3. 司会者が品質評価 (1~10点)]
    ├─ score ≥ 7 AND ギャル🔥 → Discord送信 → 終了
    └─ score < 7 OR ギャル❄️ → 新しい切り口で再検索 (最大3回)
```

---

## エージェント一覧

| # | エージェント | 役割 |
|---|---|---|
| 1 | 👨‍⚕️ 業界の権威 | 医学的エビデンス・ガイドライン重視 |
| 2 | 🏥 現場のプロ | 千葉大病院での臨床実用性（内藤視点） |
| 3 | 📈 冷徹な投資家 | 市場規模・ROI・米国株分析 |
| 4 | 🚀 他業界の達人 | F1・宇宙工学等の異分野アナロジー |
| 5 | 🧠 天才 | 常識破壊・10年後の未来予言 |
| 6 | 💅 ギャル | Vibe-Checker（エモさ・テンション判定） |
| 7 | 🎙️ 敏腕司会者 | 品質評価・リトライ判定の門番 |

---

## 24時間稼働（MBP Intel Mac）

### cronで毎朝8時に自動実行する例

```bash
# crontab -e で追記
0 8 * * * /path/to/SYMPOSION/.venv/bin/python /path/to/SYMPOSION/symposion_core.py \
    --topic "今日の医療トレンド" >> /path/to/SYMPOSION/logs/symposion.log 2>&1
```

### GitHub同期（M2 Airから確認）

```bash
# MBP側 (自動コミット cron例)
*/30 * * * * cd /path/to/SYMPOSION && git add -A && git commit -m "auto: $(date)" && git push

# M2 Air側（最新取得）
git pull
```
