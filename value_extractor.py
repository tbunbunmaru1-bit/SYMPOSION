"""
value_extractor.py — SYMPOSION 出力価値化モジュール
議論の結果（digestやdiscussion）から、内藤CEO向けの実践的な「ポートフォリオ（投資/戦略）」と「Soul Intake（学習/インプットリスト）」を抽出し、別ファイルに自動追記する。
"""

import os
import json
import datetime
from typing import Callable

PORTFOLIO_FILE = "portfolio.md"
SOUL_INTAKE_FILE = "soul_intake.md"

def init_files():
    if not os.path.exists(PORTFOLIO_FILE):
        with open(PORTFOLIO_FILE, "w", encoding="utf-8") as f:
            f.write("# 📈 資本と戦略の監視ポートフォリオ\n\nSYMPOSIONの激論から抽出された『野心と富』のターゲットリスト。\n\n---\n")
            
    if not os.path.exists(SOUL_INTAKE_FILE):
        with open(SOUL_INTAKE_FILE, "w", encoding="utf-8") as f:
            f.write("# 🧠 Soul Intake カリキュラム\n\nSYMPOSIONの深淵から提示された、内藤CEOの魂を研ぎ澄ますための『教養・体験』リスト。\n\n---\n")

def extract_and_save_value(topic: str, discussion: dict, digest: str, call_llm: Callable = None, persona: str = ""):
    """
    LLMを利用して、議論全体のコンテキストから具体的な「投資・戦略」銘柄と「学習素材」を抽出し、保存する。
    """
    if call_llm is None:
        print("  ⚠️ [Extractor] call_llm が渡されていないためスキップします。")
        return

    init_files()
    timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    print("  ⛏️ [Extractor] 議論から実益（ポートフォリオと学習リスト）を抽出・記録しています...")

    # 投資/戦略リストの抽出
    portfolio_prompt = f"""{persona}
以下の【議論と要約】の中から、「投資家」や「現場のプロ」「他業界の達人」が提示した、具体的な『投資銘柄（ティッカーなど）』や『明日から現場で実行できる冷徹な戦略（効率化・権力掌握など）』を箇条書きで抽出してください。
なければ「特になし」で構いませんが、ある場合は極めて具体的に。
出力形式:
- **[銘柄/戦略名]**: その理由と実行のポイント
"""
    msg_portfolio = [
        {"role": "system", "content": portfolio_prompt},
        {"role": "user", "content": f"テーマ: {topic}\n\n要約:\n{digest}"}
    ]
    
    # Soul Intakeの抽出
    soul_prompt = f"""{persona}
以下の【議論と要約】の中から、「天才」や「権威」「司会者」などが言及した、内藤CEOが摂取すべき『歴史上の偉人』『哲学書』『映画』『音楽』『ガジェット』などを箇条書きで抽出してください。
なければ「特になし」で構いません。
出力形式:
- **[作品名/偉人名]**: なぜ今これを摂取すべきか（その狂気や本質）
"""
    msg_soul = [
        {"role": "system", "content": soul_prompt},
        {"role": "user", "content": f"テーマ: {topic}\n\n要約:\n{digest}"}
    ]

    try:
        portfolio_result, _, _ = call_llm(msg_portfolio, "moderator", temperature=0.3)
        if "特になし" not in portfolio_result and len(portfolio_result.strip()) > 10:
            with open(PORTFOLIO_FILE, "a", encoding="utf-8") as f:
                f.write(f"### 📌 {timestamp} | テーマ: {topic}\n{portfolio_result}\n\n---\n")
                
        soul_result, _, _ = call_llm(msg_soul, "moderator", temperature=0.3)
        if "特になし" not in soul_result and len(soul_result.strip()) > 10:
            with open(SOUL_INTAKE_FILE, "a", encoding="utf-8") as f:
                f.write(f"### 📌 {timestamp} | テーマ: {topic}\n{soul_result}\n\n---\n")
                
        print("  ✅ [Extractor] 抽出完了。portfolio.md と soul_intake.md を更新しました。")
    except Exception as e:
        print(f"  ⚠️ [Extractor] 抽出中にエラー: {e}")
