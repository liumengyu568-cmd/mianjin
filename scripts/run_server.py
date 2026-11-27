"""启动 Web：python scripts/run_server.py [--port 8000]"""
import argparse

import _bootstrap  # noqa: F401
import uvicorn


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()
    uvicorn.run("api.main:app", host=a.host, port=a.port)


if __name__ == "__main__":
    main()
