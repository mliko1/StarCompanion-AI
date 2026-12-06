"""清理正式库中的历史演示数据（默认儿童、pwtest 账号及演示会话）。

注意：只删演示账号和默认儿童及其关联记录，不碰真实家长账号。
用法：
    python scripts/clean_demo_data.py --dry-run   # 只预览
    python scripts/clean_demo_data.py             # 执行清理
"""

import argparse
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from database.db import DB_PATH  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    c = sqlite3.connect(DB_PATH)
    c.execute("PRAGMA foreign_keys=ON")
    demo_users = [r[0] for r in c.execute(
        "SELECT username FROM app_user WHERE username='demo' "
        "OR username LIKE 'pwtest_%'")]
    cols = [r[1] for r in c.execute("PRAGMA table_info(child_profile)")]
    if "owner_username" in cols:
        demo_children = [r[0] for r in c.execute(
            "SELECT id FROM child_profile WHERE nickname='默认儿童' "
            "OR owner_username IS NULL")]
    else:
        demo_children = [r[0] for r in c.execute(
            "SELECT id FROM child_profile WHERE nickname='默认儿童'")]
    print("演示账号:", demo_users)
    print("演示儿童 id:", demo_children)
    if args.dry_run:
        print("（预览模式，未删除）")
        c.close()
        return

    n_sess = 0
    for cid in demo_children:
        sess = [r[0] for r in c.execute(
            "SELECT id FROM training_session WHERE child_id=?", (cid,))]
        for sid in sess:
            vids = [r[0] for r in c.execute(
                "SELECT id FROM vision_result WHERE session_id=?", (sid,))]
            for vid in vids:
                c.execute("DELETE FROM manual_review WHERE vision_record_id=?", (vid,))
            for table in ("vision_result", "step_event",
                          "prompt_record", "analysis_result", "training_report"):
                c.execute(f"DELETE FROM {table} WHERE session_id=?", (sid,))
            c.execute("DELETE FROM training_session WHERE id=?", (sid,))
            n_sess += 1
        c.execute("DELETE FROM personal_profile WHERE child_id=?", (cid,))
        c.execute("DELETE FROM child_profile WHERE id=?", (cid,))
    for u in demo_users:
        c.execute("DELETE FROM app_user WHERE username=?", (u,))
    c.commit()
    print(f"已清理 {len(demo_children)} 个演示儿童、{n_sess} 条会话、"
          f"{len(demo_users)} 个演示账号")
    c.close()


if __name__ == "__main__":
    main()
