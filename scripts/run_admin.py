"""启动测试控制台（独立端口，含抓取队列 worker）：python scripts/run_admin.py [--port 8001]"""
import argparse

import _bootstrap  # noqa: F401
import uvicorn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8001)
    a = ap.parse_args()
    uvicorn.run("api.admin_main:app", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
