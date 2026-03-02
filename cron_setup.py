"""
cron_setup.py — SYMPOSION cron 自動設定スクリプト

旧 MacBook Pro 側で一度だけ実行すると、
1日3回（8:00 / 13:00 / 20:00）の cron ジョブが自動登録される。
"""

import os
import subprocess
import sys

# ─── 設定 ────────────────────────────────────────────
TIMES = ["0 8", "0 13", "0 20"]   # 実行時刻（分 時）
# ──────────────────────────────────────────────────────

def main():
    # このスクリプトが置かれているディレクトリ = プロジェクトルート
    project_dir = os.path.dirname(os.path.abspath(__file__))
    python_bin  = os.path.join(project_dir, ".venv", "bin", "python")
    script      = os.path.join(project_dir, "symposion_core.py")
    log_dir     = os.path.join(project_dir, "logs")
    log_file    = os.path.join(log_dir, "symposion.log")

    # logs ディレクトリを作成
    os.makedirs(log_dir, exist_ok=True)

    # 追加する cron エントリを生成
    new_entries = []
    for t in TIMES:
        entry = f"{t} * * * {python_bin} {script} --once >> {log_file} 2>&1"
        new_entries.append(entry)

    # 既存の crontab を取得
    result = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    existing = result.stdout if result.returncode == 0 else ""

    # 既に登録済みの行を除外（再実行対応）
    filtered = [
        line for line in existing.splitlines()
        if "symposion_core.py" not in line
    ]

    # 新しいエントリを追加
    all_entries = filtered + new_entries
    new_crontab = "\n".join(all_entries) + "\n"

    # crontab に書き込む
    proc = subprocess.run(["crontab", "-"], input=new_crontab, text=True)
    if proc.returncode == 0:
        print("✅ cron ジョブを登録しました。\n")
        for entry in new_entries:
            print(f"  {entry}")
        print(f"\nログ出力先: {log_file}")
        print("\n⚠️  MacBook Pro をスリープさせないよう、")
        print("   システム設定 → バッテリー → 「電源アダプタ接続中はディスプレイをオフにしない」を設定してください。")
    else:
        print("❌ cron 登録に失敗しました。手動で以下を crontab -e に追加してください:")
        for entry in new_entries:
            print(f"  {entry}")


if __name__ == "__main__":
    main()
