"""
symposion_core.py — SYMPOSION メインエンジン (v4: 非同期処理 & コンテキスト圧縮 搭載)
"""

import os
import sys
import json
import argparse
import textwrap
import time
import re
import asyncio
import random
import yaml
import hashlib
import uuid
from typing import Optional, Dict, List

from dotenv import load_dotenv
from tavily import TavilyClient
from groq import Groq
from openai import OpenAI

from agents_config import AGENTS, SPEAKER_ORDER, get_agent_header, PERSONA
from memory import MemoryManager
from evidence_pack import EvidencePackBuilder
from budget_guard import BudgetGuard
import discord_sender
import value_extractor
import research_planner

# ─────────────────────────────────────────────
#  Setup & ENV
# ─────────────────────────────────────────────

load_dotenv()

TAVILY_API_KEY   = os.getenv("TAVILY_API_KEY", "")
OPENAI_API_KEY   = os.getenv("OPENAI_API_KEY", "")
GROQ_API_KEY     = os.getenv("GROQ_API_KEY", "")
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
DISCORD_WEBHOOK  = os.getenv("DISCORD_WEBHOOK_URL", "")
LLM_PROVIDER     = os.getenv("LLM_PROVIDER", "groq").lower()

# OpenAI Client
oa_client = None
if OPENAI_API_KEY:
    oa_client = OpenAI(api_key=OPENAI_API_KEY)

# DeepSeek Client
ds_client = None
if DEEPSEEK_API_KEY:
    ds_client = OpenAI(api_key=DEEPSEEK_API_KEY, base_url="https://api.deepseek.com")

# Groq Client
gr_client = None
if GROQ_API_KEY:
    gr_client = Groq(api_key=GROQ_API_KEY)

# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
#  Config Loading
# ─────────────────────────────────────────────

try:
    with open("config.yaml", "r", encoding="utf-8") as f:
        _config_text = f.read()
        CONFIG = yaml.safe_load(_config_text)
        CONFIG_HASH = hashlib.sha256(_config_text.encode()).hexdigest()[:8]
except Exception as e:
    print(f"❌ [Config] config.yaml の読み込みに失敗しました: {e}")
    sys.exit(1)

# Config Constants (Mapping to new YAML structure)
MAX_RETRIES = CONFIG["app"].get("max_retries", 3)
QUALITY_LEVEL = CONFIG["app"].get("quality_level", "L1")
JOKER_PROB = CONFIG["app"].get("joker_probability", 0.2)
STOP_RULES = CONFIG["skills"]["state_judge_skill"]["stop_rules"]
UNCERTAINTY_THRESHOLD = CONFIG["skills"]["state_judge_skill"]["uncertainty_budget"]["threshold"]

# ─────────────────────────────────────────────
#  1. Router & LLM Wrapper (v3.1)
# ─────────────────────────────────────────────

def call_llm(messages: list, agent_key: str, temperature: Optional[float] = None, task: str = "BULK_AGENT_TURN") -> tuple:
    """Router Skill: Taskに基づきProvider/Model/Paramを選択してLLMを呼び出す"""
    
    # Router Skill lookup
    routes = CONFIG["skills"]["router_skill"]["routes"]
    route = routes.get(task, routes["BULK_AGENT_TURN"]) # デフォルトはBULK
    
    provider = route["provider"]
    model = route["model"]
    temp = temperature if temperature is not None else route.get("temperature", 0.7)
    max_tokens = route.get("max_output_tokens", 500)
    
    # クライアント選択
    current_oa_client = oa_client
    current_gr_client = gr_client
    current_ds_client = ds_client
    
    # Provider Override
    client = None
    if provider == "openai": client = current_oa_client
    elif provider == "groq": client = current_gr_client
    elif provider == "deepseek": client = current_ds_client

    if not client:
        # フォールバック先を探す
        client = current_gr_client or current_oa_client or current_ds_client
        provider = "groq" if current_gr_client else ("openai" if current_oa_client else "deepseek")
        print(f"    ⚠️ Provider {route.get('provider')} が利用不可なため {provider} にフォールバックします")

    for attempt in range(MAX_RETRIES):
        try:
            kwargs = {
                "model": model,
                "messages": messages,
                "temperature": temp,
                "max_tokens": max_tokens
            }
            # DeepSeek等の特殊対応
            if provider == "deepseek" and "reasoner" in model:
                if "temperature" in kwargs: del kwargs["temperature"]
                if "max_tokens" in kwargs:
                    kwargs["max_completion_tokens"] = kwargs.pop("max_tokens")

            response = client.chat.completions.create(**kwargs)
            
            if response:
                return (
                    response.choices[0].message.content.strip(),
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens
                )
        except Exception as e:
            print(f"    ⚠️ APIエラー({provider}): {e} (Attempt {attempt+1}/{MAX_RETRIES})")
            if attempt < MAX_RETRIES - 1:
                time.sleep(2 ** attempt)
            else:
                raise e
    return "LLM Error", 0, 0


# ─────────────────────────────────────────────
#  2. Core Logistics
# ─────────────────────────────────────────────

def run_research(topic: str, angle: str = "") -> List[Dict]:
    query = f"{topic} {angle}".strip()[:350]
    print(f"\n🔍 [Research] クエリ: 「{query}」")
    client = TavilyClient(api_key=TAVILY_API_KEY)
    try:
        response = client.search(query=query, search_depth="advanced", max_results=5) # 検索結果数は固定5
        return response.get("results", [])
    except Exception as e:
        print(f"  ⚠️ Research Error: {e}")
        return []

# 派閥・好感度管理
AFFINITY: Dict[str, Dict[str, float]] = {
    # 誰が誰を気に入っているか (0.0 ~ 1.0)
    "authority": {"investor": 0.8, "practitioner": 0.3},
    "practitioner": {"authority": 0.2, "investor": 0.4},
    "investor": {"authority": 0.7, "genius": 0.5},
    "genius": {"gal": 0.6},
    "gal": {"genius": 0.9, "authority": 0.1},
    "crossindustry": {"investor": 0.6}
}

def get_affinity_context(agent_key: str) -> str:
    """エージェントの人間関係（ひいき、敵対）を文脈にする"""
    likes = [AGENTS[k]['name'] for k, v in AFFINITY.get(agent_key, {}).items() if v > 0.6]
    dislikes = [AGENTS[k]['name'] for k, v in AFFINITY.get(agent_key, {}).items() if v < 0.4]
    context = ""
    if likes: context += f"お気に入りの味方: {', '.join(likes)}。彼らの意見を肯定し、派閥を固めろ。"
    if dislikes: context += f"気に入らない敵: {', '.join(dislikes)}。彼らの綺麗事を冷徹に叩き潰せ。"
    return context

def call_agent(agent_key: str, topic: str, env_context: str, prior: str, task: str = "BULK_AGENT_TURN") -> tuple:
    agent = AGENTS[agent_key]
    affinity = get_affinity_context(agent_key)
    print(f"  {agent['emoji']} [{agent['name']}] 思考中...")
    
    user_content = textwrap.dedent(f"""
        テーマ: {topic}
        【人間関係・派閥】
        {affinity}
        {env_context}
        【これまでの論点 / State】
        {prior if prior else "なし"}
    """).strip()

    messages = [
        {"role": "system", "content": agent["system_prompt"]},
        {"role": "user",   "content": user_content},
    ]
    
    time.sleep(1)
    return call_llm(messages, agent_key, task=task)

async def generate_discussion_async(topic: str, agent_evidence: dict, shared_evidence: str, budget: BudgetGuard) -> tuple:
    discussion = {}
    
    def ev(agent_key: str) -> str:
        """エージェント専用のエビデンスパックを返す。なければ共通ベース。"""
        return agent_evidence.get(agent_key, shared_evidence)

    # ---------------------------------------------------------
    # Phase 1: 権威 -> 現場のプロ (Sequential)
    # ---------------------------------------------------------
    print("\n🚀 [Phase 1: 開戦] 権威 が先制攻撃...")
    res_auth, tin1, tout1 = await asyncio.to_thread(call_agent, "authority", topic, ev("authority"), "【指示】歴史、ルール、医学界全体の盤面を評価せよ。", "BULK_AGENT_TURN")
    budget.update(tin1, tout1)
    discussion["authority"] = res_auth
    
    print("\n🚀 [Phase 1.5] 現場のプロ が 権威 の論点を『実働』の視点で撃ち抜く...")
    res_prac, tin2, tout2 = await asyncio.to_thread(call_agent, "practitioner", topic, ev("practitioner"), f"【権威の主張】\n{res_auth}\n\n【指示】権威の『綺麗事』を、現場のドロドロした現実と圧倒的効率性で上書きせよ。", "BULK_AGENT_TURN")
    budget.update(tin2, tout2)
    discussion["practitioner"] = res_prac
    
    # 🗜️ コンテキスト圧縮 (State化)
    print("  🗜️ [State化] 司会者が第1フェーズの論点をState(JSON)へ構造化中...")
    prior_p1 = f"【権威】\n{res_auth}\n\n【プロ】\n{res_prac}"
    state_prompt = f"""{PERSONA}
以下の発言から、議論の現在地を示すStateオブジェクト（JSON形式のみ）を出力せよ。
【重要】前後に文章は一切出さず、純粋なJSONのみを返せ。
スキーマ:
{{
  "claims": [{{ "id": "C1", "statement": "主張", "owner_agent": "発言者", "has_evidence": bool }}],
  "conflicts": [{{"claim_a": "c1", "claim_b": "c2", "reason": "対立理由"}}],
  "open_questions": [{{"id": "q1", "question": "未解決の重要な問い", "priority": "high"}}],
  "decision": "現時点での仮の結論",
  "decision_boundary": "結論が変わる条件",
  "next_data_needed": [{{ "item": "必要なデータ", "why": "必要理由" }}],
  "repetition_clusters": [{{"theme":"循環テーマ", "agents":["..."], "evidence_ids":["F1","C2"], "note":"何が循環しているか"}}],
  "novelty_rank": [{{"agent":"名前", "score":0.0}}],
  "banned_next_round": {{"evidence_ids":["F1","Q1"], "themes":["ICT重要論"]}}
}}"""
    summary_msg = [
        {"role": "system", "content": state_prompt},
        {"role": "user", "content": prior_p1}
    ]
    state_p1, tin_s, tout_s = await asyncio.to_thread(call_llm, summary_msg, "moderator", task="STRUCTURED_JSON")
    budget.update(tin_s, tout_s)
    
    # ---------------------------------------------------------
    # Phase 2: 投資家 & 他業界の達人 (Parallel with Differentiation)
    # ---------------------------------------------------------
    print("\n🚀 [Phase 2: 展開] 投資家 と 他業界の達人 が State(状態)を元に思考を開始...")
    t3 = asyncio.to_thread(call_agent, "investor", topic, ev("investor"), f"【現在のState】\n{state_p1}\n\n【指示】ROI、市場価値、キャリアの流動性の視点からこのState(議論)を査定せよ。", "BULK_AGENT_TURN")
    t4 = asyncio.to_thread(call_agent, "crossindustry", topic, ev("crossindustry"), f"【現在のState】\n{state_p1}\n\n【指示】全く異なる業界（F1, NASA, Luxury等）の構造を転用し、この議論をブレイクスルーさせよ。", "BULK_AGENT_TURN")
    (res_inv, tin3, tout3), (res_cross, tin4, tout4) = await asyncio.gather(t3, t4)
    budget.update(tin3 + tin4, tout3 + tout4)
    
    discussion["investor"] = res_inv
    discussion["crossindustry"] = res_cross
    
    # Phase 2: 投資家と他業界の達人に state_p1 を渡す降、深層リサーチは
    # State.next_data_needed を設計に移行するため、不安定な正規表現検索は削除（v7.1 slim）

    print("  🗜️ [State更新] 司会者が第2フェーズの論点を統合中...")
    prior_p2 = prior_p1 + f"\n\n【投資家】\n{res_inv}\n\n【他業界】\n{res_cross}"
    summary_msg[1]["content"] = prior_p2
    state_p2, tin_s2, tout_s2 = await asyncio.to_thread(call_llm, summary_msg, "moderator", task="STRUCTURED_JSON")
    budget.update(tin_s2, tout_s2)

    # ---------------------------------------------------------
    # Phase 3: 天才 (超越) & ジョーカー (固定Red Team反証)
    # ---------------------------------------------------------
    print("\n🚀 [Phase 3: 超越と破壊] 天才 が俯瞰し、死神(Red Team) が全てを物理的・法的に反証する...")
    t5 = asyncio.to_thread(call_agent, "genius", topic, ev("genius"), f"【現在のState】\n{state_p2}\n\n【指示】歴史の特異点、ニーチェの超人思想、レオナルド・ダ・ヴィンチの狂気を用いて、これまでの凡庸な議論を破壊的に俯瞰せよ。", "BULK_AGENT_TURN")
    t6 = asyncio.to_thread(call_agent, "joker", topic, ev("joker"), f"【現在のState】\n{state_p2}\n\n【指示】これまでの計画がいかに脆いか、法規制（PL法、インフォームド・コンセント等）を突きつけて、計画を粉砕せよ。", "REDTEAM_TURN")
    (res_genius, tin5, tout5), (res_joker, tin6, tout6) = await asyncio.gather(t5, t6)
    budget.update(tin5 + tin6, tout5 + tout6)
    
    discussion["genius"] = res_genius
    discussion["joker"] = res_joker
    
    # ---------------------------------------------------------
    # Phase 4: ギャル (判定) 
    # ---------------------------------------------------------
    print("\n🚀 [Phase 4: 最終審判] 毒舌のギャル が最終ジャッジ...")
    prior_p3 = prior_p2 + f"\n\n【天才】\n{res_genius[:300]}...\n\n【死神】\n{res_joker[:300]}..."
    gal_instruction = f"【これまでの全議論】\n{prior_p3}\n\n【現在の分析State】\n{state_p2}\n\n【指示】この議論が専攻医の魂を震わせる『構造的戦略』を提示しているか、それとも凡庸な『Boringな正論』に終始しているか判定せよ。もしBoringなら、全力で（美学を持って）否定し、前提を破壊するクリティカルな問いを投げろ。"
    res_gal_info = await asyncio.to_thread(call_agent, "gal", topic, ev("gal"), gal_instruction, "BULK_AGENT_TURN")
    res_gal, tin_gal, tout_gal = res_gal_info
    budget.update(tin_gal, tout_gal)
    discussion["gal"] = res_gal
    
    # 最終Stateの出力
    summary_msg[1]["content"] = prior_p3 + f"\n\n【ギャル】\n{res_gal}"
    final_state, tin_fs, tout_fs = await asyncio.to_thread(call_llm, summary_msg, "moderator", task="STRUCTURED_JSON")
    budget.update(tin_fs, tout_fs)
    
    print(f"  💰 {budget.get_status_report()}")
    return discussion, final_state


# ─────────────────────────────────────────────
#  3. 自律型：次世代テーマ生成 (Oracle)
# ─────────────────────────────────────────────

def generate_next_topic(memory: MemoryManager) -> str:
    """
    地下貯蔵庫の記憶と、最新のニュースを掛け合わせて『今、内藤CEOが議論すべき劇薬テーマ』を生成する。
    """
    print(f"  🔮 [Oracle] 外界のニュースと過去の記憶を同期中...")
    
    # 1. 外界の刺激 (最新ニュース) を取得
    news_research = run_research("最新 医療テック 投資 哲学 ニュース 2024 2025")
    news_text = "\n".join(r.get("content", "")[:300] for r in news_research[:3])

    # 2. 過去の記録 (SQLiteから抽出)
    recent_topics = memory.get_recent_topics(5)
    past_summary = ", ".join(recent_topics) if recent_topics else "なし"

    system_prompt = f"""{PERSONA}
あなたは円卓を支配する司会者の深層意識です。
【外界の刺激】
{news_text[:1000]}
【過去の議論テーマ】
{past_summary}

これらを踏まえ、内藤くんが、今日この瞬間に目を通すべき『劇薬』のような新テーマを1つ生成してください。
- 医療、投資、歴史、哲学の交差点を狙い、世間のニュースの裏側にある残酷な真実を暴け。
- 出力はテーマの1行のみにせよ。"""

    messages = [{"role": "system", "content": system_prompt}]
    msg, _, _ = call_llm(messages, "moderator", task="ORACLE_EVIDENCE_BUILD")
    return msg

# ─────────────────────────────────────────────
#  4. Main Engine
# ─────────────────────────────────────────────

async def _build_shared_evidence(
    run_id: str, research_round: int, topic: str,
    all_results: List[Dict], mem_context: str,
) -> str:
    """全エージェント共有のエビデンスパックを1回だけ構築して返す。"""
    filtered = EvidencePackBuilder.filter_by_quality(all_results)
    builder = EvidencePackBuilder(f"{run_id}_r{research_round}")
    builder.add_search_results(filtered)
    builder.add_memories(mem_context)
    return await builder.build_structured_json_async(topic, call_llm)


async def run_symposion_async(topic: str, dry_run: bool = False):
    run_id = str(uuid.uuid4())
    print(f"\n{'='*50}\n🏛️  SYMPOSION 起動 (Run: {run_id[:8]} | Config: {CONFIG_HASH})\n📌  テーマ: {topic}\n{'='*50}\n")

    memory = MemoryManager()
    mem_context = await asyncio.to_thread(memory.load_relevant, topic)

    budget = BudgetGuard(
        max_tokens=CONFIG["budgets"]["per_run"]["max_tokens_per_topic"],
        alert_threshold=CONFIG["budgets"]["per_run"]["alert_threshold"]
    )

    max_regen_rounds = CONFIG["policy"].get("max_partial_regen_rounds", 2)

    current_angle = ""   # 前回Judgeが指定した「不足した角度」
    discussion: Dict = {}
    final_state: str = "{}"
    last_score = 0

    # ═══════════════════════════════════════════════════════
    #  外部ループ: リサーチ反復（品質不足→リサーチからやり直し）
    # ═══════════════════════════════════════════════════════
    for research_round in range(MAX_RETRIES):
        sep = "─" * 50
        print(f"\n{sep}")
        label = f"新角度: {current_angle}" if current_angle else "初回リサーチ"
        print(f"🔬 [Research Round {research_round + 1}/{MAX_RETRIES}] {label}")

        # ── Step 1: 動的リサーチプラン生成 ──────────────────
        max_tavily = CONFIG["budgets"]["per_run"].get("max_tavily_calls", 2)
        print("  🗺️  [Planner] リサーチ計画を立案中...")
        research_plan = await asyncio.to_thread(
            research_planner.plan_research,
            topic, mem_context, current_angle, call_llm, PERSONA, max_tavily
        )
        search_queries = research_plan.get("search_queries", [topic])
        agent_focus    = research_planner.get_agent_focus(research_plan)
        controversy    = research_plan.get("core_controversy", "")
        if controversy:
            print(f"  🎯 中心争点: {controversy}")
        print(f"  🔎 検索クエリ ({len(search_queries)}本): {search_queries}")

        # ── Step 2: 検索（max_tavily_calls 回まで） ──────────
        print(f"\n🔍 [Search] Tavily 検索中（最大{max_tavily}回）...")
        search_tasks = [asyncio.to_thread(run_research, q) for q in search_queries]
        gathered = await asyncio.gather(*search_tasks)
        all_raw: List[Dict] = [item for results in gathered for item in results]
        total_raw = len(all_raw)

        # ── Step 3: 品質フィルタ ────────────────────────────
        print("  🔬 [Quality Filter] 低品質・重複ソースを除外中...")
        all_filtered = EvidencePackBuilder.filter_by_quality(all_raw)
        print(f"  ✅ {len(all_filtered)}/{total_raw} 件を採用（除外: {total_raw - len(all_filtered)} 件）")

        # ── Step 4: 共有エビデンスパック構築（1回のみ）────────
        print("  📦 エビデンスパックを構築中...")
        evidence_context = await _build_shared_evidence(
            run_id, research_round, topic, all_filtered, mem_context
        )
        # 全エージェントに共有エビデンス + 個別フォーカスヒントを渡す
        agent_evidence = {
            k: f"{evidence_context}\n\n【あなたの注目焦点】\n{agent_focus.get(k, '')}"
            for k in list(AGENTS.keys())
        }
        print(f"  ✅ エビデンスパック完成（全エージェント共有）")

        # ── Step 5: 円卓議論 ────────────────────────────────
        discussion, final_state = await generate_discussion_async(
            topic, agent_evidence, evidence_context, budget
        )

        # ── Step 6: 内部ループ（部分再生成） ────────────────
        inner_verdict = "continue"

        for round_idx in range(max_regen_rounds):
            if budget.is_exhausted:
                print("    💰 予算上限に達しました。ループを停止します。")
                inner_verdict = "stop"
                break

            print(f"  ⚖️  [Judge-Q/T] 議論を評価中 (Regen Round {round_idx})...")
            judge_prompt = f"""{PERSONA}
議論を監査し、以下の【Control JSON】のみを出力せよ。
1. **Judge-Q**: 議論の質（スコア、未解決の問い）を評価。
2. **Judge-T**: 各エージェントの発言が Evidence Pack（[F_xxxx]等）に基づいているか監査。根拠なき主張は不合格。
3. **限界効用**: 直近の改善が微小なら停止を推奨。

【採点ルール強化】
- 同一テーマの言い換え（例：『ICT重要』『連携重要』『多面的必要』の反復）は強制減点。
- 直前2名とEvidence IDが重複している場合は evidence_audit_score を大幅減点。
- 『具体KPI/具体手順/具体反証』がない抽象語は無効発言として扱う。
- **解像度（Granularity）不足の排除**: 「症例を増やす」「勉強する」「コミュニケーションを密にする」等の、専攻医にとって自明すぎる正論（Platitude）を出した者は即座に bad_agents に入れ、Score を 1-3 に下げよ。
- **独自性（Uniqueness）の評価**: 他業界の構造を病院の特定のデスク、特定の時間帯、特定の人物（教授、医局長等）の行動にまで落とし込んでいる提案を「合格」とせよ。

【出力JSONスキーマ】
{{
  "score": 1-10,
  "uncertainty_score": 0.0-1.0,
  "evidence_audit_score": 0.0-1.0,
  "bad_agents": ["ID"],
  "verdict": "stop" | "continue",
  "next_step": "research" | "regen" | "finish",
  "new_angle": "追加リサーチまたは深掘り用の視点",
  "feedback": "エージェントへの修正指示",
  "reason": "判定理由",
  "regen_instructions": {{
    "agents_to_regen": ["..."],
    "constraints": ["次はF1禁止","次は反証から開始","KPIを必ず入れる"],
    "required_new_evidence": ["C3","U2"],
    "mode_switch": "debate|trial|market"
  }}
}}
判定条件: Score >= {STOP_RULES['min_score']} かつ Audit >= 0.7 で 'stop'。
※重要：【JSON ONLY 強化】出力は純粋なJSONのみ。前後の文章・コードフェンス・コメントは一切禁止。"""

            judge_msg = [{"role": "system", "content": judge_prompt}, {"role": "user", "content": str(discussion)}]

            try:
                judge_raw, tj_in, tj_out = await asyncio.to_thread(call_llm, judge_msg, "moderator", task="STRUCTURED_JSON")
                budget.update(tj_in, tj_out)
                judge_res = json.loads(re.search(r'\{.*\}', judge_raw, re.DOTALL).group())

                score      = judge_res.get("score", 0)
                uncertainty = judge_res.get("uncertainty_score", 1.0)
                verdict    = judge_res.get("verdict", "continue")
                next_step  = judge_res.get("next_step", "finish")

                print(f"    -> Score: {score}/10, Audit: {judge_res.get('evidence_audit_score')}, Verdict: {verdict}, Next: {next_step}")

                # a. 限界効用停止
                if round_idx > 0 and (score - last_score) < 0.5:
                    print("    🛑 [Diminishing Returns] 改善が停滞したため終了します。")
                    inner_verdict = "stop"
                    break
                last_score = score

                # b. 合格 → 終了
                if verdict == "stop" or next_step == "finish":
                    inner_verdict = "stop"
                    break

                # c. Judgeが「リサーチからやり直し」を要求 → 外部ループへ
                if next_step == "research":
                    current_angle = judge_res.get("new_angle", "")
                    print(f"    🔄 [Judge→Research] 品質不足。新角度でリサーチを再開: {current_angle}")
                    inner_verdict = "research"
                    break

                # d. 不確実性が高い場合は補足リサーチ → 部分再生成
                if uncertainty > UNCERTAINTY_THRESHOLD:
                    add_angle = judge_res.get("new_angle", topic)
                    print(f"    🔍 [High Uncertainty] 補足リサーチを実行: {add_angle}")
                    raw_add = await asyncio.to_thread(run_research, add_angle)
                    add_filtered = EvidencePackBuilder.filter_by_quality(raw_add)
                    evidence_context = await _build_shared_evidence(
                        run_id, research_round * 10 + round_idx, topic, add_filtered, mem_context
                    )
                    # agent_evidence も更新
                    for k in agent_evidence:
                        agent_evidence[k] = f"{evidence_context}\n\n【あなたの注目焦点】\n{agent_focus.get(k, '')}"
                    judge_res["next_step"] = "regen"

                # e. 部分再生成
                if judge_res.get("next_step") == "regen":
                    bad_agents = judge_res.get("bad_agents", SPEAKER_ORDER)
                    print(f"    🔄 [Partial Regen] エージェント {bad_agents} を再構成中...")
                    feedback = judge_res.get("feedback", "Evidenceに基づき議論を深めよ。")

                    async def regen_agent(k):
                        task_type = "REDTEAM_TURN" if k == "joker" else "BULK_AGENT_TURN"
                        res, tin, tout = await asyncio.to_thread(
                            call_agent, k, topic, evidence_context,
                            f"【修正指示】\n{feedback}\n\n【議論の現在地】\n{final_state}", task_type
                        )
                        return k, res, tin, tout

                    regen_tasks = [regen_agent(k) for k in bad_agents if k in AGENTS]
                    if regen_tasks:
                        regen_results = await asyncio.gather(*regen_tasks)
                        for k, res, tin, tout in regen_results:
                            discussion[k] = res
                            budget.update(tin, tout)

            except Exception as e:
                print(f"    ⚠️ Control Loop Error: {e}")
                inner_verdict = "stop"
                break

        # 外部ループの継続判定
        if inner_verdict == "stop":
            print(f"\n✅ [Round {research_round + 1}] 品質基準を達成（Score: {last_score}）")
            break
        elif inner_verdict == "research":
            # current_angle が設定済み → 外部ループ継続
            continue
        else:
            # regen ループが正常終了（stop/research が出なかった）→ 完了扱い
            break

    # メタタグ抽出 (debate_meta)
    print("  🧠 [メタ推論] 司会者がCEOの思考と議論のパターンを分析中...")
    meta_prompt = f"""{PERSONA}
以下の議論から、思考の癖や価値観を抽出し、指定のメタタグをJSON形式で出力せよ。
スキーマ:
{{
  "axes": {{"ROI": 0.0-1.0, "Authority": 0.0-1.0, "Pragmatism": 0.0-1.0, "Novelty": 0.0-1.0, "Ethics": 0.0-1.0, "LongTerm": 0.0-1.0}},
  "stance": {{"海外志向": 0.0-1.0, "地元貢献": 0.0-1.0, "短期": 0.0-1.0, "長期": 0.0-1.0, "攻め": 0.0-1.0, "守り": 0.0-1.0}},
  "friction": {{"選択肢過多": 0.0-1.0, "情報不足": 0.0-1.0, "恐怖": 0.0-1.0, "完璧主義": 0.0-1.0, "確信不足": 0.0-1.0}},
  "trigger_words": ["キーワード1", "キーワード2"],
  "decision_style": {{"data_driven": 0.0-1.0, "story_driven": 0.0-1.0, "authority_weight": 0.0-1.0}}
}}
必ずJSONのみ出力すること。"""
    meta_msg = [
        {"role": "system", "content": meta_prompt},
        {"role": "user", "content": str(discussion)}
    ]
    meta_info = await asyncio.to_thread(call_llm, meta_msg, "moderator", task="STRUCTURED_JSON")
    debate_meta, tm_in, tm_out = meta_info
    budget.update(tm_in, tm_out)
    
    # 評価・レポート
    print("\n🎙️ [司会者] 議論を最終レポートに凝縮しています...")
    digest_msg = [{"role": "system", "content": AGENTS["moderator"]["moderator_digest"]["system_prompt"]},
                  {"role": "user", "content": f"議論: {str(discussion)[:4000]}"}]
    digest_info = await asyncio.to_thread(call_llm, digest_msg, "moderator", task="EDITING_FINAL")
    digest, td_in, td_out = digest_info
    budget.update(td_in, td_out)

    # 出力フォーマット作成
    report = f"🏛️ **SYMPOSION 円卓会議レポート**\n📌 テーマ: **{topic}**\n\n"
    for k in SPEAKER_ORDER:
        report += f"{get_agent_header(k)}\n{discussion[k]}\n\n"
    report += f"{'━'*40}\n{digest}"

    # 保存 (StateとMetaを含む)
    await asyncio.to_thread(memory.save, topic, discussion, 1, debate_meta, final_state)
    
    print("\n" + report)
    
    # 【出力の価値化】ポートフォリオと学習リストの抽出保存
    await asyncio.to_thread(value_extractor.extract_and_save_value, topic, discussion, digest, call_llm, PERSONA)

    if not dry_run:
        await asyncio.to_thread(discord_sender.send_message, report, DISCORD_WEBHOOK)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--topic", "-t")
    parser.add_argument("--auto", action="store_true", help="自律走行モード：テーマを自動生成して無限に回す")
    parser.add_argument("--once", action="store_true", help="cron用：テーマを自動生成して1回だけ実行して終了")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if LLM_PROVIDER == "groq" and not GROQ_API_KEY:
        print("❌ LLM_PROVIDER が groq ですが、GROQ_API_KEY が不足しています。")
        return
    if LLM_PROVIDER == "deepseek" and not DEEPSEEK_API_KEY:
        print("❌ LLM_PROVIDER が deepseek ですが、DEEPSEEK_API_KEY が不足しています。")
        return

    if args.once:
        # cron 用：1回実行して終了
        memory = MemoryManager()
        topic = generate_next_topic(memory)
        print(f"🎯 今回のテーマ: {topic}")
        asyncio.run(run_symposion_async(topic, dry_run=args.dry_run))
    elif args.auto:
        print("🏎️  自律走行モード。テーマを自動生成し、節度を持って巡回します。")
        memory = MemoryManager()
        while True:
            topic = generate_next_topic(memory)
            asyncio.run(run_symposion_async(topic, dry_run=args.dry_run))
            print("\n⏳ 3時間待機して次の議論へ向かいます（節度ある巡回）...")
            time.sleep(3 * 3600)
    else:
        if not args.topic:
            print("❌ テーマ (--topic)、1回実行 (--once)、自律モード (--auto) のいずれかを指定してください。")
            return
        asyncio.run(run_symposion_async(args.topic, dry_run=args.dry_run))

if __name__ == "__main__":
    main()
