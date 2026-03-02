"""
discord_bot.py — SYMPOSION Discord連携ボット
Discordのメッセージを監視し、「!symposion [テーマ]」で議論をトリガーする。
"""

import os
import asyncio
import discord
from dotenv import load_dotenv
import symposion_core

load_dotenv()
TOKEN = os.getenv("DISCORD_BOT_TOKEN")

# Botの権限設定
intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

@client.event
async def on_ready():
    print(f"✅ Logged in as {client.user} (ID: {client.user.id})")
    print("🤖 SYMPOSION is ready to accept commands.")

@client.event
async def on_message(message):
    # Bot自身のメッセージは無視
    if message.author == client.user:
        return

    # コマンド検知: !symposion テーマ
    if message.content.startswith("!symposion"):
        # `!symposion ` 以降の文字列をテーマとして取得
        topic = message.content[len("!symposion"):].strip()
        
        if not topic:
            await message.channel.send("⚠️ テーマが指定されていません。\n使用例: `!symposion アキレス腱断裂の最新手術法`")
            return

        # 起動メッセージを送信
        await message.channel.send(f"🔥 **SYMPOSION 招集**\n内藤CEOからの指令を受理しました。\n📌 テーマ: **{topic}**\n\n円卓の狂人たちがただちに思考を開始します。完了までお待ちください...")
        
        # 議論を非同期で実行（ブロッキングを防ぐためバックグラウンドタスク化）
        try:
            # symposion_core の設定をリロード（必要に応じて）
            # ここでは直接 asyncio.create_task で実行
            asyncio.create_task(run_symposion_task(topic, message.channel))
        except Exception as e:
            await message.channel.send(f"❌ エラーが発生しました: {e}")

async def run_symposion_task(topic: str, channel):
    """
    SYMPOSIONのメインエンジンを呼び出し、完了後にメッセージを投稿するタスク。
    """
    print(f"\n[Discord Bot] 議論タスク開始: {topic}")
    try:
        # symposion_core から出力をDiscordに送る処理は元のWebhookを使うか、
        # ここで直接channel.sendするか選べるが、既存のコード (v4) がWebhookを送るので
        # ここでは純粋にエンジンを回すのみ。
        await symposion_core.run_symposion_async(topic=topic, dry_run=False)
        print(f"\n[Discord Bot] 議論タスク完了: {topic}")
        # Webhookで主要な結果は送られるため、Botからは完了通知のみ
        await channel.send(f"✅ **{topic}** の議論が完了し、レポートを提出しました。")
    except Exception as e:
        print(f"Error in task: {e}")
        await channel.send(f"❌ 議論中に致命的なエラーが発生しました。\n`{e}`")

def main():
    if not TOKEN:
        print("❌ DISCORD_BOT_TOKENが設定されていません。.envを確認してください。")
        return
    
    print("🚀 Starting Discord Bot...")
    client.run(TOKEN)

if __name__ == "__main__":
    main()
