"""起動の入口: python -m photo_report"""
from __future__ import annotations

import argparse
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from . import __version__
from .config import Settings
from .errors import AppError


def _free_port(start: int) -> int:
    # 既定の番号がふさがっていたら、近くの空きを探す(ほかのアプリと番号が重なっても起動できるように)
    for port in range(start, start + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("空いているポートが見つかりません。--port で番号を指定してください。")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m photo_report", description="現場の写真を整理して、報告書のPDFにする")
    ap.add_argument("--data", default="photo-report-data", help="写真と報告書を保存するフォルダ(既定: 今いる場所の photo-report-data)")
    ap.add_argument("--port", type=int, default=8710)
    ap.add_argument("--no-browser", action="store_true", help="ブラウザを自動で開かない")
    ap.add_argument("--version", action="version", version=__version__)
    args = ap.parse_args(argv)

    import uvicorn

    from .web import create_app

    settings = Settings(data_dir=Path(args.data).expanduser().resolve())
    try:
        app = create_app(settings)
    except AppError as e:
        print(f"起動できません: {e.message}", file=sys.stderr)
        return 2
    port = _free_port(args.port)
    url = f"http://127.0.0.1:{port}/"
    print(f"現場報告書 {__version__}")
    print(f"  画面: {url}")
    print(f"  保存先: {settings.data_dir}")
    # 出力をファイルやパイプへ流すと溜め込まれ、開く場所が見えないまま待たせるので、ここで出し切る
    print("  終わるときは、この画面で Ctrl+C を押します。", flush=True)
    if not args.no_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    # 127.0.0.1 だけで待ち受ける。同じ LAN の他の機器からは開けない。
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
