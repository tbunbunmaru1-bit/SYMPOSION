"""
memory.py — SYMPOSION メモリ管理モジュール (v4: SQLite & TF-IDFベクトル検索搭載)
大量の議論を高速かつ安全に保存・検索するため、JSONからSQLiteへ移行。
"""
import sqlite3
import json
import os
import datetime
import re
from typing import List, Dict, Optional
import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

class MemoryManager:
    def __init__(self, db_path: str = "memory.db", old_json_path: str = "memory.json"):
        self.db_path = db_path
        self._init_db()
        self._migrate_from_json(old_json_path)

    def _init_db(self):
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            # 議論詳細テーブル
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS discussions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    round_num INTEGER,
                    discussion_json TEXT NOT NULL,
                    meta_json TEXT,
                    final_state_json TEXT
                )
            ''')
            
            # 既存テーブルへのカラム追加 (SQLite用 Alter Table ハック)
            try:
                cursor.execute("ALTER TABLE discussions ADD COLUMN meta_json TEXT")
            except sqlite3.OperationalError:
                pass # すでにカラムがあれば無視

            try:
                cursor.execute("ALTER TABLE discussions ADD COLUMN final_state_json TEXT")
            except sqlite3.OperationalError:
                pass

            # イベントログテーブル
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    phase TEXT,
                    agent TEXT,
                    model_used TEXT,
                    tokens_in INTEGER,
                    tokens_out INTEGER,
                    latency_ms INTEGER,
                    verdict TEXT,
                    errors TEXT,
                    payload_json TEXT
                )
            ''')
            try:
                cursor.execute("CREATE INDEX idx_events_run_id ON events (run_id)")
            except sqlite3.OperationalError:
                pass
            
            # 検索用メタデータテーブル
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS abstracts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    topic TEXT UNIQUE NOT NULL,
                    timestamp TEXT NOT NULL,
                    summary TEXT,
                    search_text TEXT
                )
            ''')
            conn.commit()

    def _migrate_from_json(self, old_json_path: str):
        if not os.path.exists(old_json_path):
            return
        
        # 移行済みかチェック
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT COUNT(*) FROM abstracts")
            if cursor.fetchone()[0] > 0:
                return # すでにデータがあれば移行しない

        print("  [Memory] 既存の memory.json を SQLite に移行します...")
        try:
            with open(old_json_path, "r", encoding="utf-8") as f:
                old_data = json.load(f)
            
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                
                # topics -> discussions
                for topic, entries in old_data.get("topics", {}).items():
                    for entry in entries:
                        cursor.execute('''
                            INSERT INTO discussions (topic, timestamp, round_num, discussion_json)
                            VALUES (?, ?, ?, ?)
                        ''', (topic, entry.get("timestamp", ""), entry.get("round", 1), json.dumps(entry.get("discussion", {}), ensure_ascii=False)))
                
                # abstracts -> abstracts
                for abs_entry in old_data.get("abstracts", []):
                    cursor.execute('''
                        INSERT OR REPLACE INTO abstracts (topic, timestamp, summary, search_text)
                        VALUES (?, ?, ?, ?)
                    ''', (abs_entry.get("topic", ""), abs_entry.get("timestamp", ""), abs_entry.get("summary", ""), abs_entry.get("search_text", "")))
                
                conn.commit()
            print("  [Memory] SQLite移行完了。以後は memory.db を使用します。")
        except Exception as e:
            print(f"  [Memory] 移行エラー: {e}")

    def save(self, topic: str, discussion: Dict[str, str], round_num: int, meta_json: str = "{}", final_state_json: str = "{}"):
        timestamp = datetime.datetime.now().isoformat()
        full_text = " ".join(discussion.values())
        summary = discussion.get("moderator", "")[:500]
        search_text = f"{topic} {full_text[:1000]}"
        
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            # 議論全データ保存
            cursor.execute('''
                INSERT INTO discussions (topic, timestamp, round_num, discussion_json, meta_json, final_state_json)
                VALUES (?, ?, ?, ?, ?, ?)
            ''', (topic, timestamp, round_num, json.dumps(discussion, ensure_ascii=False), meta_json, final_state_json))
            
            # 検索用メタデータ保存
            cursor.execute('''
                INSERT OR REPLACE INTO abstracts (topic, timestamp, summary, search_text)
                VALUES (?, ?, ?, ?)
            ''', (topic, timestamp, summary, search_text))
            
            conn.commit()

    def get_abstracts(self) -> List[Dict]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT topic, summary, search_text FROM abstracts')
            rows = cursor.fetchall()
            return [{"topic": r[0], "summary": r[1], "search_text": r[2]} for r in rows]

    def get_recent_topics(self, limit: int = 5) -> List[str]:
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('SELECT topic FROM abstracts ORDER BY timestamp DESC LIMIT ?', (limit,))
            rows = cursor.fetchall()
            return [r[0] for r in rows]

    def load_relevant(self, current_topic: str) -> str:
        abstracts = self.get_abstracts()
        if not abstracts:
            return "（関連する過去の記憶は見当たりません）"

        past_texts = [a["search_text"] for a in abstracts]
        
        try:
            vectorizer = TfidfVectorizer()
            tfidf_matrix = vectorizer.fit_transform(past_texts + [current_topic])
            
            # 最後の要素(current_topic)と、それ以外のコサイン類似度
            cosine_sim = cosine_similarity(tfidf_matrix[-1:], tfidf_matrix[:-1])[0]
            related_indices = np.argsort(cosine_sim)[::-1]
            
            relevant_entries = []
            for idx in related_indices:
                score = cosine_sim[idx]
                if score < 0.1: continue # 類似度が低すぎるものは除外
                
                a = abstracts[idx]
                # 自分自身（完全一致トピック）は再利用の邪魔になるため除外傾向にする場合があるが、
                # 今回は過去の結論から引用するため採用する。
                if a["topic"] == current_topic: continue
                
                relevant_entries.append(
                    f"【過去の関連議論: {a['topic']}】(親和性: {score:.2f})\n"
                    f"要旨: {a['summary']}"
                )
                if len(relevant_entries) >= 3: break

            if not relevant_entries:
                return "（関連する過去の記憶は見当たりません）"

            return "\n\n".join(relevant_entries)
            
        except Exception as e:
            print(f"  ⚠️ メモリ検索中にエラー: {e}")
            return "（メモリ検索準備中）"

    def log_event(self, run_id: str, phase: str, agent: str, model_used: str, tokens_in: int, tokens_out: int, latency_ms: int, verdict: str, errors: str, payload_dict: dict):
        timestamp = datetime.datetime.now().isoformat()
        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute('''
                INSERT INTO events (run_id, timestamp, phase, agent, model_used, tokens_in, tokens_out, latency_ms, verdict, errors, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (run_id, timestamp, phase, agent, model_used, tokens_in, tokens_out, latency_ms, verdict, errors, json.dumps(payload_dict, ensure_ascii=False)))
            conn.commit()
