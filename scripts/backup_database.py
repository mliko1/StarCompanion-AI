"""SQLite 在线备份工具（数据库应用设计大赛交付物）。

用 sqlite3.Connection.backup() 做热备份，避免直接复制 db 文件在 WAL 模式下
漏掉未 checkpoint 的数据；可选 SHA-256 校验和，便于交付时验证完整性。

用法：
    python scripts/backup_database.py                 # 备份到 data/backups/
    python scripts/backup_database.py --output D:/backup/xingban.db
    python scripts/backup_database.py --list          # 列出已有备份
"""

import argparse
import datetime
import hashlib
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from database.db import DB_PATH  # noqa: E402

BACKUP_DIR = os.path.join(ROOT, "data", "backups")


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def backup(output=None):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    if not output:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        output = os.path.join(BACKUP_DIR, f"xingban_{stamp}.db")
    output = os.path.abspath(output)
    os.makedirs(os.path.dirname(output), exist_ok=True)

    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(output)
    try:
        src.backup(dst)          # 热备份，自动包含 WAL 中的最新提交
    finally:
        dst.close()
        src.close()

    print(f"备份完成: {output}")
    print(f"大小: {os.path.getsize(output)} bytes")
    print(f"SHA-256: {sha256(output)}")
    return output


def list_backups():
    if not os.path.isdir(BACKUP_DIR):
        print("暂无备份")
        return
    files = sorted((f for f in os.listdir(BACKUP_DIR) if f.endswith(".db")),
                   reverse=True)
    if not files:
        print("暂无备份")
        return
    for name in files:
        path = os.path.join(BACKUP_DIR, name)
        size = os.path.getsize(path)
        print(f"{name}  {size} bytes  {datetime.datetime.fromtimestamp(
            os.path.getmtime(path)).strftime('%Y-%m-%d %H:%M:%S')}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", help="备份文件路径")
    parser.add_argument("--list", action="store_true", help="列出已有备份")
    args = parser.parse_args()
    if args.list:
        list_backups()
    else:
        backup(args.output)


if __name__ == "__main__":
    main()
