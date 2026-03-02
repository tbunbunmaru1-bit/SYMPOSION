# SYMPOSION — 実装計画書

## 概要

「SYMPOSION（シンポシオン）」は、任意のテーマに対して**7人のAIエージェントが円卓会議**を行い、
一般論・退屈な内容を排除しながら深い考察を生み出す**多角議論型・思考深化システム**。

- **検索**: Tavily API (`search_depth="advanced"`)
- **LLM**: Groq (`llama-3.3-70b-versatile`)
- **出力**: Discord Webhook（2000文字上限対応・分割送信）
- **稼働環境**: Intel MBP (24h稼働) + GitHub経由でM2 Airと同期

---

## システム全体フロー

```
[入力: テーマ]
    ↓
[1. Tavily検索] ─── search_depth="advanced"で深掘り
    ↓
[2. 7エージェント発言生成] ─── Groq (llama-3.3-70b-versatile)
    ↓
[3. 司会者による品質評価]
    ├─ "面白い/深い" → [4. Discord送信] → 終了
    └─ "一般論/幼稚/ギャルNG" → [新しい切り口生成] → [1]へ戻る (最大3回)
```

---

## ファイル構成

### `agents_config.py`

7エージェントの性格・システムプロンプト・発言スタイルを定義する設定ファイル。

| エージェント | 役割 | キャラクター |
|---|---|---|
| 👨‍⚕️ 業界の権威 | 医学的エビデンス・ガイドラインを重視する保守派 | 厳格・論文引用多用 |
| 🏥 現場のプロ | 千葉大病院での臨床実用性を追求する内藤視点 | 現実的・即戦力重視 |
| 📈 冷徹な投資家 | 市場規模・ROI・米国株銘柄への影響を分析 | データドリブン・冷静 |
| 🚀 他業界の達人 | F1・宇宙工学・ラグジュアリー等の異分野知見を結びつける | 大胆・斜め上視点 |
| 🧠 天才 | 常識破壊・10年後の未来予言 | 圧倒的・孤高 |
| 💅 ギャル | 「エモいか？」「テンション上がるか？」を直感判定するVibe-Checker | 率直・感情的 |
| 🎙️ 敏腕司会者 | 議論を統合し品質評価。ギャルNGなら再検索を指示する門番 | 統制・的確 |

---

### `discord_sender.py`

Discord Webhook送信専用モジュール。

- **2000文字上限を考慮した自動分割送信**
- メッセージ整形（絵文字・見出し付き）
- エラーハンドリング（3回リトライ付き）
- レート制限対策（チャンク間 1秒スリープ）

---

### `symposion_core.py`

メインの議論・ループ制御ロジック。

**主要関数:**

| 関数 | 役割 |
|---|---|
| `run_research(topic, angle)` | Tavily APIでadvanced検索 |
| `generate_discussion(groq_client, topic, research)` | 6エージェントが順番に発言 |
| `evaluate_discussion(groq_client, topic, discussion, gal_speech)` | 司会者が品質スコア(1-10)とJSON評価を返す |
| `format_output(topic, discussion, loop)` | Discord用の絵文字・見出し付きフォーマット |
| `main_loop(topic, dry_run)` | 評価スコア閾値(7/10)未満なら新角度で再ループ (最大3回) |

**品質評価ロジック:**
```python
if score < 7 or gal_verdict == "❄️ COLD":
    new_angle = evaluation["new_angle"]  # 司会者が生成
    research  = run_research(topic, new_angle)  # ループ継続
else:
    discord_sender.send(formatted_output)  # 送信して完了
```

---

## エージェントプロンプト設計

### 1. 業界の権威 👨‍⚕️
- PubMed・国際ガイドラインを必ず引用し、エビデンスレベルを明示
- 感情論を嫌い、批判的吟味を必ず加える
- 「〜というRCTが示しています」「ガイドラインではGrade A推奨として〜」が口癖

### 2. 現場のプロ 🏥
- 「今日の外来・病棟で使えるか？」を最優先
- 千葉大病院・研修医の現実的なワークフローへの影響を語る
- 「現場では〜」「実際に患者さんと向き合うと〜」が口癖

### 3. 冷徹な投資家 📈
- 市場規模($B)・CAGR・関連米国株ティッカーを具体的に挙げる
- リスクと機会を定量的に評価。感情・倫理は排除
- 「Market cap」「Alpha」「ROI」「ポジション」が口癖

### 4. 他業界の達人 🚀
- F1・NASA・LVMH等、医療と無関係な分野のフレームワークを強引に適用
- 「F1のDRSシステムと構造が同一で〜」「NASAのフェイルセーフ設計の観点から〜」が口癖
- 論理的厳密性より「発想の飛躍」を優先

### 5. 天才 🧠
- 現在の常識を「過渡期の幼稚なもの」と評し、2035年の視点から俯瞰
- AI×バイオ融合・デジタルツイン手術・量子生命科学など過激な未来像を語る
- 「それは過渡期の話だ」「2035年には〜は消滅する」が口癖

### 6. ギャル 💅
- 「エモいか」「内藤くんのテンションが上がるか」だけで判定
- 一般論・教科書的内容は「眠くなる〜」「既知すぎ〜」と容赦なく切り捨てる
- 最後に必ず `総合Vibe: 🔥 HOT / ❄️ COLD` で締める

### 7. 敏腕司会者 🎙️
- 独自性(3点) + 実用性(3点) + 興奮度(4点) = 合計10点で評価
- ギャル❄️またはスコア<7で必ず `"verdict": "retry"` を返す
- 出力は純粋なJSON形式のみ（前後に余計な文章なし）

---

## 検証計画

### 静的チェック
```bash
python3 -m py_compile agents_config.py discord_sender.py symposion_core.py
```

### 機能テスト（dry-run）
```bash
python symposion_core.py --topic "GLP-1受容体作動薬の外科手術への影響" --dry-run
```
- コンソールに各エージェントの発言が表示されること
- 司会者のスコアが7未満なら再検索ループが動くこと

### 本番テスト
```bash
python symposion_core.py --topic "アキレス腱断裂の最新手術法"
```
- Discordのチャンネルにメッセージが届くこと
- 2000文字超の場合に自動分割されること

> [!IMPORTANT]
> 実行前に `.env` ファイルに以下を設定する必要があります:
> ```
> TAVILY_API_KEY=your_key
> GROQ_API_KEY=your_key
> DISCORD_WEBHOOK_URL=your_webhook_url
> ```
