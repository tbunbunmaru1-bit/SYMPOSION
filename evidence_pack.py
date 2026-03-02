import json
import hashlib
import asyncio
import re
from typing import List, Dict
from urllib.parse import urlparse

class EvidencePackBuilder:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self.raw_data = []

    @staticmethod
    def filter_by_quality(
        results: List[Dict],
        min_score: float = 0.3,
        max_per_domain: int = 1,
    ) -> List[Dict]:
        """
        Tavily の score フィールドで低品質・低信頼性の結果を除外し、
        同一ドメインの重複も排除する。

        Args:
            results:        Tavily search results
            min_score:      この値未満の score を持つ結果は除外（デフォルト 0.3）
            max_per_domain: 同一ドメインから採用する最大件数（デフォルト 1）
        Returns:
            フィルタ済みの結果リスト（score 降順）
        """
        if not results:
            return []

        # score 降順でソート（score キーがなければ 0 扱い）
        sorted_results = sorted(results, key=lambda r: r.get("score", 0), reverse=True)

        seen_domains: Dict[str, int] = {}
        filtered = []

        for r in sorted_results:
            score = r.get("score", 0)
            if score < min_score:
                continue

            # ドメイン抽出
            url = r.get("url", "")
            try:
                domain = urlparse(url).netloc or url
            except Exception:
                domain = url

            seen_domains[domain] = seen_domains.get(domain, 0) + 1
            if seen_domains[domain] > max_per_domain:
                continue

            filtered.append(r)

        return filtered

    def add_search_results(self, tavily_results: List[Dict]):
        for res in tavily_results:
            content = res.get("content", "")
            if not content: continue
            self.raw_data.append({
                "text": content[:1000],
                "url": res.get("url", ""),
                "source": "search"
            })

    def add_memories(self, memories: str):
        if not memories or "記憶は見当たりません" in memories: return
        self.raw_data.append({
            "text": memories,
            "source": "memory"
        })

    async def build_structured_json_async(self, topic: str, call_llm_func) -> str:
        """
        LLM (Oracle) を使用して、散らばった情報を構造化JSONに変換する。
        """
        if not self.raw_data:
            return json.dumps({"facts": [], "quotes": [], "uncertainties": [], "glossary": {}})

        prompt = f"""あなたは知の集積者『Oracle』です。
与えられた生データから、以下の要件を満たす【Evidence Pack JSON】を生成せよ。

【厳格ルール】
1. 【JSON ONLY 強化】出力は純粋なJSONのみ。解説や前文は一切禁止。文字列内の改行はJSONとして有効な範囲でのみ使用可。
2. 重複排除は『同一ソース・同一主張の言い換え』のみ。異なる次元（教育/運用/財務/法務/政治）の同方向主張は統合禁止。
3. factsは抽象総論を禁止。『誰が/どの工程で/何が/どれだけ』の粒度を優先。
4. **戦略的価値の優先**: 単なる医療知識ではなく、内藤くん（20代専攻医）が組織内で資源（手術枠、症例、時間、予算）を獲得するための『武器』となる情報、または既存システムの『不備・矛盾・脆弱性』を優先して抽出せよ。
5. 争点（Yes/Noで答えられる問い）を最低3つ定義し、各争点に Pro(賛成) と Con(反証) のEvidence IDを必ず1つ以上紐付けよ。
6. 【医療カテゴリの読み替え】
   - Definition: 対象問題の定義（例：専門医取得障壁）
   - Epidemiology: 規模/頻度（例：受験者数推移）
   - Guidelines: 制度/規程/院内ルール（特に『解釈の余地』があるもの）
   - Risk: 患者安全・法務・キャリア・政治リスク
   - Counter-arguments: 現場反対（コスト、入力負担）
   - Survival-Hacks: 既存の枠組みを無視または活用して目的を達成する具体的手段。

【JSONスキーマ】
{{
  "topic": "{topic}",
  "facts": [{{ "id": "F1", "text": "事実内容", "source_url": "url|null", "quality": "high|medium|low", "why_it_matters": "内藤CEOにとっての重要性" }}],
  "quotes": [{{ "id": "Q1", "quote": "過去の発言/記憶", "source_url": "url|null" }}],
  "counterfacts": [{{ "id": "C1", "text": "反対意見/反証", "source_url": "url|null", "quality": "high|medium|low" }}],
  "uncertainties": [{{ "id": "U1", "text": "不明点/議論の余地", "what_would_resolve": "何を調べれば解決するか" }}],
  "glossary": [{{ "term": "専門用語", "definition": "解説" }}],
  "search_queries_used": ["実際に使用した検索クエリ"],
  "dimensions": ["clinical","education","operations","finance","legal","politics","informatics"],
  "controversies": [
    {{
      "id":"V1",
      "question":"Yes/Noで割れる争点",
      "pro_evidence_ids":["F1","Q1"],
      "con_evidence_ids":["C1","U1"],
      "decision_metric":"決着KPI",
      "what_data_would_decide":"勝負を決める追加データ"
    }}
  ],
  "evidence_tags": [
    {{"evidence_id":"F1","dimension":"operations","stance":"pro","granularity":"specific","reusability":"low"}}
  ]
}}

トピック: {topic}
生データ:
{json.dumps(self.raw_data, ensure_ascii=False)}"""

        msg = [{"role": "system", "content": prompt}]
        # symposion_core の call_llm を外部から注入
        res, _, _ = await asyncio.to_thread(call_llm_func, msg, "moderator", task="ORACLE_EVIDENCE_BUILD")
        
        # 不要なMarkdown装飾等の除去
        clean_res = re.search(r'\{.*\}', res, re.DOTALL)
        return clean_res.group() if clean_res else res
