"""
research_planner.py — SYMPOSION 動的リサーチプランナー (v2)

【設計思想】
エージェントの差分は「検索ソース」ではなく「解釈レンズ（プロンプト）」で出す。
Tavily は最大 max_tavily_calls 回（通常2回）に絞り、全エージェントが
同じ情報プールを異なる視点から読み解く。

plan_research() が返すもの:
  - search_queries: 1〜2本の鋭い検索クエリ
  - agent_focus:    各エージェントが「このエビデンスの中で何に注目すべきか」のヒント
  - core_controversy: 中心争点（Yes/No）
"""

import json
import re
from typing import Dict, Callable, List


# フォールバック用フォーカスヒント（Plannerが失敗した時のみ使用）
_DEFAULT_FOCUS = {
    "authority":     "制度・ガイドライン・医局の権力構造・承認フローの盲点を探せ",
    "practitioner":  "明日の外来・当直・オペで使える具体的な行動戦術を探せ",
    "investor":      "市場規模・ROI・破壊的技術・キャリアの資本化可能性を探せ",
    "crossindustry": "F1・宇宙・軍事・製造業など異業界の成功構造を転用できる箇所を探せ",
    "genius":        "歴史的特異点・哲学・パラダイムシフトの萌芽を探せ",
    "joker":         "法的リスク・訴訟・倫理・規制・失敗事例の地雷を探せ",
    "gal":           "若手医師のリアルな本音・現代感性・生存戦略に関する事実を探せ",
}


def plan_research(
    topic: str,
    mem_context: str,
    prev_angle: str,
    call_llm_func: Callable,
    persona: str,
    max_queries: int = 2,
) -> Dict:
    """
    テーマ・過去記憶・前回の不足角度を元に、
    少数の鋭い検索クエリと各エージェントの「注目焦点」を設計する。

    Returns:
        {
            "core_controversy": "中心争点（Yes/No 1文）",
            "search_queries": ["query1", "query2"],   # max max_queries 本
            "agent_focus": {
                "authority": "このエビデンスで見るべき視点",
                ...
            }
        }
    """
    prev_note = (
        f"\n【前回の議論で不足した角度・再調査が必要な視点】\n{prev_angle}"
        if prev_angle else ""
    )

    prompt = f"""{persona}
あなたは「知の設計者」として、最小のリソースで最大の洞察を得るリサーチ計画を立案する。

テーマ: {topic}
【過去の記憶・既知事項】
{mem_context[:400]}{prev_note}

【指示】
1. このテーマを深く理解するために最も重要な検索クエリを**{max_queries}本だけ**選べ。
   - 「〜とは」「〜について」等の一般検索禁止。具体的な数値・人物・機関名を含む鋭い問いにせよ。
   - 1本目: テーマの核心（制度・事実・構造）を狙う
   - 2本目: テーマの「穴」「矛盾」「異分野との接点」を狙う（prev_angleがあればそれを優先）
2. 各エージェントが「この検索結果から何を読み取るべきか」の焦点ヒントを1文で与えよ。

【出力JSONスキーマ（JSONのみ。前後の文章・コードフェンス不要）】
{{
  "core_controversy": "このテーマのYes/No中心争点（1文）",
  "search_queries": ["クエリ1", "クエリ2"],
  "agent_focus": {{
    "authority":     "権威が注目すべき視点（1文）",
    "practitioner":  "現場のプロが注目すべき視点（1文）",
    "investor":      "投資家が注目すべき視点（1文）",
    "crossindustry": "他業界の達人が注目すべき視点（1文）",
    "genius":        "天才が注目すべき視点（1文）",
    "joker":         "死神が注目すべき視点（1文）",
    "gal":           "ギャルが注目すべき視点（1文）"
  }}
}}"""

    messages = [{"role": "system", "content": prompt}]
    try:
        raw, _, _ = call_llm_func(messages, "moderator", task="STRUCTURED_JSON")
        match = re.search(r'\{.*\}', raw, re.DOTALL)
        if match:
            plan = json.loads(match.group())
            if "search_queries" in plan and "agent_focus" in plan:
                # クエリ数を上限に絞る
                plan["search_queries"] = plan["search_queries"][:max_queries]
                return plan
    except Exception as e:
        print(f"  ⚠️ [Planner] 計画生成エラー: {e}。デフォルト設定を使用します。")

    # フォールバック
    return {
        "core_controversy": "",
        "search_queries": [topic, f"{topic} 問題点 リスク 法的 失敗事例"],
        "agent_focus": _DEFAULT_FOCUS.copy(),
    }


def get_agent_focus(plan: Dict) -> Dict[str, str]:
    """plan から agent_focus を取得。不足キーはデフォルトで補完。"""
    focus = dict(_DEFAULT_FOCUS)
    focus.update(plan.get("agent_focus", {}))
    return focus
