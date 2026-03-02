"""
discord_sender.py — SYMPOSION Discord Webhook 送信モジュール
2000文字上限を考慮した自動分割送信・リトライ対応。
"""

import os
import time
import requests
from typing import Optional

# ─────────────────────────────────────────────
#  Constants
# ─────────────────────────────────────────────

DISCORD_CHAR_LIMIT = 1990  # 安全マージンを取って1990文字
MAX_RETRIES = 3
RETRY_WAIT_SEC = 2


# ─────────────────────────────────────────────
#  Core Functions
# ─────────────────────────────────────────────

def _split_message(text: str, limit: int = DISCORD_CHAR_LIMIT) -> list[str]:
    """
    メッセージを Discord の上限に合わせて分割する。
    コードブロックや段落の途中で切れないよう、改行を優先して分割する。
    """
    if len(text) <= limit:
        return [text]

    chunks = []
    current_chunk = ""

    for line in text.splitlines(keepends=True):
        # この行を追加すると上限を超える場合
        if len(current_chunk) + len(line) > limit:
            if current_chunk:
                chunks.append(current_chunk.rstrip())
                current_chunk = ""
        # 1行自体が上限を超える場合（強制分割）
        if len(line) > limit:
            while line:
                space = limit - len(current_chunk)
                current_chunk += line[:space]
                line = line[space:]
                if len(current_chunk) >= limit:
                    chunks.append(current_chunk.rstrip())
                    current_chunk = ""
        else:
            current_chunk += line

    if current_chunk.strip():
        chunks.append(current_chunk.rstrip())

    return chunks


def _post_to_webhook(
    webhook_url: str,
    content: str,
    username: str = "SYMPOSION",
    avatar_url: Optional[str] = None,
) -> bool:
    """
    単一チャンクを Discord Webhook に送信する。
    失敗時は MAX_RETRIES 回まで再試行する。
    """
    payload: dict = {"content": content, "username": username}
    if avatar_url:
        payload["avatar_url"] = avatar_url

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.post(webhook_url, json=payload, timeout=10)
            if resp.status_code in (200, 204):
                return True
            else:
                print(
                    f"  [Discord] ⚠️  HTTP {resp.status_code} (attempt {attempt}/{MAX_RETRIES}): {resp.text[:200]}"
                )
        except requests.exceptions.RequestException as e:
            print(f"  [Discord] ⚠️  RequestException (attempt {attempt}/{MAX_RETRIES}): {e}")

        if attempt < MAX_RETRIES:
            time.sleep(RETRY_WAIT_SEC * attempt)

    print(f"  [Discord] ❌ 送信失敗（{MAX_RETRIES}回試行）")
    return False


def send_message(
    content: str,
    webhook_url: Optional[str] = None,
    username: str = "SYMPOSION 🏛️",
    avatar_url: Optional[str] = None,
) -> bool:
    """
    任意長のメッセージを Discord Webhook に送信する（自動分割対応）。

    Args:
        content:     送信するテキスト
        webhook_url: Webhook URL（省略時は環境変数 DISCORD_WEBHOOK_URL を使用）
        username:    Discord上の表示名
        avatar_url:  アバター画像URL（省略可）

    Returns:
        bool: 全チャンク送信成功なら True
    """
    url = webhook_url or os.getenv("DISCORD_WEBHOOK_URL", "")
    if not url:
        raise ValueError(
            "Discord Webhook URL が設定されていません。"
            "環境変数 DISCORD_WEBHOOK_URL を設定するか引数で渡してください。"
        )

    chunks = _split_message(content)
    total = len(chunks)
    success_all = True

    print(f"  [Discord] 📤 {total}チャンクに分割して送信開始...")
    for i, chunk in enumerate(chunks, 1):
        print(f"  [Discord] 送信中 [{i}/{total}] ({len(chunk)}文字)")
        ok = _post_to_webhook(url, chunk, username=username, avatar_url=avatar_url)
        if not ok:
            success_all = False
        # Rate limit 対策（Discord は 5リクエスト/5秒が目安）
        if i < total:
            time.sleep(1.0)

    status = "✅ 完了" if success_all else "⚠️ 一部失敗"
    print(f"  [Discord] 送信{status}")
    return success_all


def send_header(topic: str, loop_count: int, webhook_url: Optional[str] = None) -> None:
    """
    円卓会議のヘッダーメッセージを送信する。
    """
    msg = (
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🏛️  **SYMPOSION 円卓会議**\n"
        f"📌  テーマ: **{topic}**\n"
        f"🔄  ループ回数: {loop_count} / 3\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    send_message(msg, webhook_url=webhook_url)


def send_footer(score: int, webhook_url: Optional[str] = None) -> None:
    """
    円卓会議のフッター（品質スコア）を送信する。
    """
    bar = "█" * score + "░" * (10 - score)
    msg = (
        "\n━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🎙️  **司会者 品質スコア**: [{bar}] {score}/10\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
    )
    send_message(msg, webhook_url=webhook_url)
