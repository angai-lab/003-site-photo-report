"""画面とやり取りする小さなサーバー。手元の PC の中だけで使う前提で、入口を絞る。"""
from __future__ import annotations

import json
import logging
import mimetypes
from pathlib import Path
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import __version__, demo
from .config import CATEGORIES, PER_PAGE_CHOICES, Settings
from .errors import AppError, NotFound
from .store import Store

log = logging.getLogger("photo_report")
# Windows では、ファイルの種類を PC の登録内容から決める。.js が別の種類で登録されている PC だと、
# nosniff と合わさって画面のプログラムが動かない。ここで決めておく。
for _type, _ext in (("text/javascript", ".js"), ("text/css", ".css"), ("image/svg+xml", ".svg")):
    mimetypes.add_type(_type, _ext)
STATIC = Path(__file__).parent / "static"
_LOCAL_HOSTS = ("127.0.0.1", "localhost", "[::1]")
_HEADER = "x-photo-report"

# 画面が読み込めるものを自分自身に限る。写真の説明などに何か仕込まれても、外へ送れないようにする。
_CSP = ("default-src 'self'; img-src 'self' blob:; style-src 'self'; script-src 'self'; font-src 'self'; "
        "frame-src 'self'; object-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'")


class Guard:
    """入口の検査。

    - Host: 127.0.0.1 / localhost 以外の名前で来た要求を断る(別のサイトの名前をこの PC に向け直す手口への備え)。
    - 書き込み: 画面が必ず付ける独自ヘッダーを求める。別のサイトのページからは、このヘッダーを付けた要求を送れない。
      Origin が付いていれば、それも自分自身と一致することを確かめる。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        host = headers.get("host", "")
        name = host.rsplit(":", 1)[0] if not host.endswith("]") else host
        if name not in _LOCAL_HOSTS:
            return await _plain(send, 403, "この名前では使えません。")
        if scope["method"] not in ("GET", "HEAD"):
            origin = headers.get("origin")
            if headers.get(_HEADER) != "1" or (origin is not None and origin != f"http://{host}"):
                return await _plain(send, 403, "画面以外からの書き込みは受け付けません。")

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] += [
                    (b"content-security-policy", _CSP.encode()),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"cross-origin-resource-policy", b"same-origin"),
                ]
                # 画面の部品は、毎回サーバーに確かめさせる。アプリを入れ替えたあとに古い画面が残らないように
                # (開発中、ブラウザが古い app.js を使い続けたことがあった)。書体は変わらないので対象外。
                path = scope.get("path", "")
                if path.startswith("/static/") and not path.startswith("/static/fonts/"):
                    message["headers"].append((b"cache-control", b"no-cache"))
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _plain(send, status: int, text: str) -> None:
    body = json.dumps({"error": text}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def create_app(settings: Settings) -> Starlette:
    store = Store(settings)
    lim = settings.limits

    async def _json(request: Request) -> dict:
        try:
            data = await request.json()
        except Exception:
            raise AppError("要求の形が正しくありません。") from None
        if not isinstance(data, dict):
            raise AppError("要求の形が正しくありません。")
        return data

    def index(request: Request):
        return FileResponse(STATIC / "index.html", headers={"cache-control": "no-store"})

    def info(request: Request):
        return JSONResponse({"version": __version__, "categories": CATEGORIES, "per_page_choices": PER_PAGE_CHOICES,
                             "limits": {"max_file_mb": lim.max_file_bytes // (1024 * 1024), "max_photos": lim.max_photos_per_case,
                                        "caption_max": lim.caption_max, "text_max": lim.text_max, "summary_max": lim.summary_max},
                             "data_dir": str(settings.data_dir)})

    def cases(request: Request):
        return JSONResponse(store.list_cases(request.query_params.get("q", "")))

    async def case_create(request: Request):
        return JSONResponse(await run_in_threadpool(store.create_case, await _json(request)), status_code=201)

    def case_get(request: Request):
        return JSONResponse(store.get_case(request.path_params["cid"]))

    async def case_patch(request: Request):
        return JSONResponse(await run_in_threadpool(store.update_case, request.path_params["cid"], await _json(request)))

    def case_delete(request: Request):
        store.delete_case(request.path_params["cid"])
        return Response(status_code=204)

    async def photos_add(request: Request):
        cid = request.path_params["cid"]
        # 全体の大きさを、読み始める前に見る。上限をはるかに超える要求を受け取り続けないため。
        total = int(request.headers.get("content-length") or 0)
        if total > lim.max_file_bytes * 8:
            raise AppError("一度に送る量が多すぎます。写真を分けて追加してください。", code="too_large")
        form = await request.form(max_files=lim.max_photos_per_case, max_fields=8, max_part_size=lim.max_file_bytes + 1024)
        results = []
        for up in form.getlist("files"):
            name = getattr(up, "filename", "") or ""
            try:
                data = await up.read()
                got = await run_in_threadpool(store.add_photo, cid, data, name)
                results.append({"name": name, "ok": True, **got})
            except NotFound:
                raise
            except AppError as e:
                results.append({"name": name, "ok": False, "error": e.message, "code": e.code})
            except Exception as e:  # noqa: BLE001
                # 1枚の思わぬ失敗で、同じ回に送ったほかの写真の結果まで失わせない。記録には種類だけ残す(ファイル名は書かない)。
                log.warning("写真を追加できませんでした: %s", type(e).__name__)
                results.append({"name": name, "ok": False, "error": "この写真は追加できませんでした。元の写真を確かめてください。", "code": "failed"})
        await form.close()
        return JSONResponse({"results": results, "case": await run_in_threadpool(store.get_case, cid)})

    async def photo_patch(request: Request):
        cid = request.path_params["cid"]
        await run_in_threadpool(store.update_photo, cid, request.path_params["pid"], await _json(request))
        return JSONResponse(await run_in_threadpool(store.get_case, cid))

    def photo_delete(request: Request):
        cid = request.path_params["cid"]
        store.remove_photo(cid, request.path_params["pid"])
        return JSONResponse(store.get_case(cid))

    def photo_rotate(request: Request):
        cid = request.path_params["cid"]
        store.rotate_photo(cid, request.path_params["pid"])
        return JSONResponse(store.get_case(cid))

    async def order_put(request: Request):
        cid = request.path_params["cid"]
        await run_in_threadpool(store.reorder, cid, (await _json(request)).get("ids"))
        return JSONResponse(await run_in_threadpool(store.get_case, cid))

    def image(request: Request):
        thumb = request.query_params.get("size") == "thumb"
        body = store.image_bytes(request.path_params["cid"], request.path_params["fid"], thumb=thumb)
        # 写しは作ったら変えないので、長く覚えさせてよい
        return Response(body, media_type="image/jpeg", headers={"cache-control": "private, max-age=31536000, immutable"})

    def draft_pdf(request: Request):
        body = store.draft_pdf(request.path_params["cid"])
        return Response(body, media_type="application/pdf", headers={"cache-control": "no-store", "content-disposition": "inline"})

    async def approve(request: Request):
        cid = request.path_params["cid"]
        got = await run_in_threadpool(store.approve, cid, (await _json(request)).get("approver", ""))
        return JSONResponse({**got, "case": await run_in_threadpool(store.get_case, cid)})

    def version_file(request: Request):
        cid, no, name = request.path_params["cid"], request.path_params["no"], request.path_params["name"]
        body = store.version_file(cid, no, name)
        case = store.get_case(cid)
        ext = name.rsplit(".", 1)[1]
        label = "報告書" if ext == "pdf" else "写真台帳"
        fname = f"{label}_{case['site_name']}_{cid}_v{no}.{ext}".replace("/", "_").replace("\\", "_")
        disp = "inline" if request.query_params.get("inline") == "1" and ext == "pdf" else "attachment"
        return Response(body, media_type="application/pdf" if ext == "pdf" else "text/csv; charset=utf-8",
                        headers={"content-disposition": f"{disp}; filename*=UTF-8''{quote(fname)}", "cache-control": "no-store"})

    def settings_get(request: Request):
        return JSONResponse(store.get_settings())

    async def settings_put(request: Request):
        return JSONResponse(await run_in_threadpool(store.put_settings, await _json(request)))

    def demo_load(request: Request):
        return JSONResponse({"created": demo.load(store)})

    async def on_error(request: Request, exc: Exception):
        if isinstance(exc, AppError):
            return JSONResponse({"error": exc.message, "code": exc.code}, status_code=exc.status)
        # 中身(現場名やファイル名)を記録に書かない。種類だけ残す。
        log.error("unexpected error: %s", type(exc).__name__)
        return JSONResponse({"error": "思わぬ失敗が起きました。もう一度試してください。"}, status_code=500)

    routes = [
        Route("/", index),
        Route("/api/info", info),
        Route("/api/cases", cases), Route("/api/cases", case_create, methods=["POST"]),
        Route("/api/cases/{cid}", case_get), Route("/api/cases/{cid}", case_patch, methods=["PATCH"]),
        Route("/api/cases/{cid}", case_delete, methods=["DELETE"]),
        Route("/api/cases/{cid}/photos", photos_add, methods=["POST"]),
        Route("/api/cases/{cid}/photos/{pid}", photo_patch, methods=["PATCH"]),
        Route("/api/cases/{cid}/photos/{pid}", photo_delete, methods=["DELETE"]),
        Route("/api/cases/{cid}/photos/{pid}/rotate", photo_rotate, methods=["POST"]),
        Route("/api/cases/{cid}/order", order_put, methods=["PUT"]),
        Route("/api/cases/{cid}/img/{fid}", image),
        Route("/api/cases/{cid}/draft.pdf", draft_pdf),
        Route("/api/cases/{cid}/approve", approve, methods=["POST"]),
        Route("/api/cases/{cid}/versions/{no:int}/{name}", version_file),
        Route("/api/settings", settings_get), Route("/api/settings", settings_put, methods=["PUT"]),
        Route("/api/demo", demo_load, methods=["POST"]),
        Mount("/static", StaticFiles(directory=STATIC), name="static"),
    ]
    app = Starlette(routes=routes, exception_handlers={AppError: on_error, Exception: on_error})
    app.add_middleware(Guard)
    app.state.store = store
    return app
