"""启动独立演示环境：演示数据写入 data/xingban_demo.db，不污染正式库。

用法：
    python scripts/start_demo_env.py
    python scripts/start_demo_env.py --port 8001
"""

import argparse
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_DB = os.path.join(ROOT, "data", "xingban_demo.db")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    env = os.environ.copy()
    env["XINGBAN_DB_PATH"] = DEMO_DB
    env["XINGBAN_SEED_DEMO"] = "1"
    print(f"[demo] 独立数据库: {DEMO_DB}")
    print(f"[demo] 端口: {args.port}")
    sys.stdout.flush()
    subprocess.run([sys.executable, "-m", "uvicorn", "server.main:app",
                    "--host", "0.0.0.0", "--port", str(args.port)],
                   cwd=ROOT, env=env, check=False)


if __name__ == "__main__":
    main()
