"""見本の現場写真を、OpenAI の画像生成 API で作る(内部用。公開一式には含めない)。

実在の現場・人物・会社を写さないため、見本は生成した架空の写真にしている。
使い方: python tools/make_sample_photos.py   (できたものは sample-data/photos-src/ に PNG で置く。既にあるものは作り直さない)
キーは ~/.config/openai/api_key か環境変数 OPENAI_API_KEY。画面にもログにも出さない。
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "sample-data" / "photos-src"
SPEC = ROOT / "tools" / "sample_photos.json"
MODEL = os.environ.get("PHOTO_MODEL", "gpt-image-2")
QUALITY = os.environ.get("PHOTO_QUALITY", "medium")

# 全部の写真に付ける条件。人物・読める文字・商標を入れないのは、実在の誰か・どこかに見えないようにするため。
STYLE = (
    " Candid documentation photo taken by a maintenance worker with a smartphone in Japan, natural daylight or"
    " ordinary indoor lighting, slightly imperfect framing, realistic, no people, no faces, no hands,"
    " no readable text, no logos, no brand names, no license plates, no watermarks."
)


def _key() -> str:
    k = os.environ.get("OPENAI_API_KEY", "").strip()
    if not k:
        f = Path.home() / ".config" / "openai" / "api_key"
        k = f.read_text().strip() if f.exists() else ""
    if not k:
        sys.exit("APIキーが見つかりません")
    return k


def _post(url: str, body: bytes, ctype: str) -> dict:
    req = urllib.request.Request(url, data=body, headers={"Authorization": f"Bearer {_key()}", "Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        # 応答の本文だけを短く返す。要求のヘッダー(キー入り)は絶対に出さない。
        try:
            msg = json.loads(e.read()).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        raise RuntimeError(f"HTTP {e.code} {msg[:160]}") from None
    except Exception as e:  # 通信の失敗など
        raise RuntimeError(f"{type(e).__name__}") from None


def _generate(item: dict) -> bytes:
    body = json.dumps({"model": MODEL, "prompt": item["prompt"] + STYLE, "size": item.get("size", "1536x1024"),
                       "n": 1, "quality": QUALITY}).encode()
    return base64.b64decode(_post("https://api.openai.com/v1/images/generations", body, "application/json")["data"][0]["b64_json"])


def _edit(item: dict) -> bytes:
    base = (OUT / f"{item['base']}.png").read_bytes()
    b = uuid.uuid4().hex
    parts = []
    for k, v in (("model", MODEL), ("prompt", item["prompt"] + " Keep the exact same camera position, framing, background and lighting as the input photo." + STYLE),
                 ("size", item.get("size", "1536x1024")), ("quality", QUALITY)):
        parts.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="image"; filename="base.png"\r\nContent-Type: image/png\r\n\r\n'.encode() + base + b"\r\n")
    parts.append(f"--{b}--\r\n".encode())
    return base64.b64decode(_post("https://api.openai.com/v1/images/edits", b"".join(parts), f"multipart/form-data; boundary={b}")["data"][0]["b64_json"])


def _run(item: dict) -> str:
    dst = OUT / f"{item['id']}.png"
    if dst.exists():
        return f"skip {item['id']}"
    try:
        data = _edit(item) if item.get("base") else _generate(item)
    except RuntimeError as e:
        return f"ERR  {item['id']} {e}"
    dst.write_bytes(data)
    return f"ok   {item['id']} {len(data)//1024}KB"


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    items = json.loads(SPEC.read_text(encoding="utf-8"))
    only = set(sys.argv[1:])
    if only:
        items = [i for i in items if i["id"] in only]
    # 元になる写真を先に作り、それを直した写真(作業後)をあとで作る
    for group in ([i for i in items if not i.get("base")], [i for i in items if i.get("base")]):
        with ThreadPoolExecutor(4) as ex:
            for line in ex.map(_run, group):
                print(line, flush=True)


if __name__ == "__main__":
    main()
