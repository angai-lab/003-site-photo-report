"""受入条件 C10(入口の検査)と、画面が使う API の通し。"""
from __future__ import annotations

import pytest
from starlette.testclient import TestClient

from conftest import CASE, make_image
from photo_report.web import create_app

OK = {"X-Photo-Report": "1"}


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8710") as c:
        yield c


def test_c10_other_host_names_are_refused(client):
    assert client.get("/api/cases").status_code == 200
    for host in ("evil.example", "127.0.0.1.evil.example", "192.168.1.5:8710", "example.com:8710"):
        assert client.get("/api/cases", headers={"Host": host}).status_code == 403
        assert client.get("/", headers={"Host": host}).status_code == 403


def test_c10_writes_need_header_and_same_origin(client):
    # 印のヘッダーが無い書き込み(別のサイトのフォームやスクリプトから送れる形)は断る
    assert client.post("/api/cases", json={}).status_code == 403
    assert client.post("/api/demo").status_code == 403
    # ヘッダーがあっても、Origin が別のサイトなら断る
    for origin in ("https://evil.example", "http://localhost:9999", "null"):
        assert client.post("/api/cases", json={}, headers={**OK, "Origin": origin}).status_code == 403
    assert client.get("/api/cases").json() == []
    assert client.post("/api/cases", json={}, headers={**OK, "Origin": "http://127.0.0.1:8710"}).status_code == 201
    for method in ("put", "patch", "delete"):
        assert getattr(client, method)("/api/cases/C-0001").status_code == 403


def test_security_headers(client):
    r = client.get("/")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'self'" in csp and "unsafe-inline" not in csp and "unsafe-eval" not in csp
    assert r.headers["x-content-type-options"] == "nosniff"
    # 画面の部品は古いものを使い続けさせない。書体は覚えさせてよい
    assert client.get("/static/app.js").headers["cache-control"] == "no-cache"
    assert "no-cache" not in client.get("/static/fonts/OFL-Inter.txt").headers.get("cache-control", "")


def test_page_has_no_inline_script_or_outside_links(client):
    import re
    from photo_report.web import STATIC
    for name in ("index.html", "app.js", "app.css"):
        text = (STATIC / name).read_text(encoding="utf-8")
        assert not re.search(r"https?://(?!www\.w3\.org/)", text), name  # 外へ取りに行くものが無い
        assert "innerHTML" not in text and "insertAdjacentHTML" not in text and "eval(" not in text, name
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert not re.search(r"<script(?![^>]*\bsrc=)", html) and " style=" not in html and " onclick=" not in html


def test_flow_through_api(client):
    assert client.put("/api/settings", json={"company": "テスト設備(架空)", "contact": ""}, headers=OK).status_code == 200
    cid = client.post("/api/cases", json={}, headers=OK).json()["id"]
    assert client.patch(f"/api/cases/{cid}", json=CASE, headers=OK).status_code == 200
    files = [("files", ("a.jpg", make_image(gps=True), "image/jpeg")), ("files", ("b.txt", b"not an image", "text/plain")),
             ("files", ("c.png", make_image(fmt="PNG", color=(9, 9, 9)), "image/png"))]
    r = client.post(f"/api/cases/{cid}/photos", files=files, headers=OK).json()
    assert [x["ok"] for x in r["results"]] == [True, False, True] and r["results"][1]["code"] == "not_image"
    photos = r["case"]["photos"]
    assert len(photos) == 2
    assert client.post(f"/api/cases/{cid}/approve", json={"approver": "承認 花子"}, headers=OK).status_code == 409
    for p in photos:
        assert client.patch(f"/api/cases/{cid}/photos/{p['id']}", json={"caption": "説明", "category": "作業後"}, headers=OK).status_code == 200
    ids = [p["id"] for p in photos][::-1]
    assert [p["id"] for p in client.put(f"/api/cases/{cid}/order", json={"ids": ids}, headers=OK).json()["photos"]] == ids
    assert client.post(f"/api/cases/{cid}/photos/{ids[0]}/rotate", headers=OK).status_code == 200
    img = client.get(f"/api/cases/{cid}/img/{photos[0]['file_id']}?size=thumb")
    assert img.headers["content-type"] == "image/jpeg" and b"TestPhone" not in img.content
    draft = client.get(f"/api/cases/{cid}/draft.pdf")
    assert draft.content[:5] == b"%PDF-" and draft.headers["cache-control"] == "no-store"
    done = client.post(f"/api/cases/{cid}/approve", json={"approver": "承認 花子"}, headers=OK).json()
    assert done["version_no"] == 1 and done["case"]["status"]["state"] == "approved"
    assert done["case"]["versions"][0]["photo_count"] == 2
    pdf1 = client.get(f"/api/cases/{cid}/versions/1/report.pdf")
    assert pdf1.content == client.get(f"/api/cases/{cid}/versions/1/report.pdf").content
    assert "attachment" in pdf1.headers["content-disposition"]
    csv = client.get(f"/api/cases/{cid}/versions/1/ledger.csv")
    assert csv.content.startswith(b"\xef\xbb\xbf") and "a.jpg" in csv.text
    assert client.get(f"/api/cases/{cid}/versions/2/report.pdf").status_code == 404
    assert client.get(f"/api/cases/{cid}/versions/1/..%2f..%2fphoto-report.sqlite3").status_code == 404
    assert client.delete(f"/api/cases/{cid}", headers=OK).status_code == 409
    assert client.get("/api/cases?q=テスト現場").json()[0]["id"] == cid
    assert client.get("/api/cases?q=どこにもない").json() == []


def test_errors_do_not_leak_details(client):
    r = client.get("/api/cases/C-9999")
    assert r.status_code == 404 and set(r.json()) == {"error", "code"}
    assert client.post("/api/cases", content=b"{broken", headers={**OK, "Content-Type": "application/json"}).status_code == 400
    assert client.patch("/api/cases/C-9999", json={"site_name": "x"}, headers=OK).status_code == 404


def test_demo_loads_three_cases_once(tmp_path):
    from photo_report.config import Settings
    with TestClient(create_app(Settings(data_dir=tmp_path / "demo")), base_url="http://127.0.0.1:8710") as client:
        _demo(client)


def _demo(client):
    assert client.post("/api/demo", headers=OK).json() == {"created": 3}
    assert client.post("/api/demo", headers=OK).json() == {"created": 0}
    cases = client.get("/api/cases").json()
    assert sorted(c["status"]["state"] for c in cases) == ["approved", "draft", "draft"]
    assert sum(c["photo_count"] for c in cases) == 25


def test_one_unexpected_failure_does_not_lose_the_batch(client, monkeypatch):
    # 1枚が思わぬ形で失敗しても、同じ回のほかの写真の結果は返す。中身は表示しない
    from photo_report import images

    cid = client.post("/api/cases", json={}, headers=OK).json()["id"]
    real = images.normalize

    def flaky(data, limits):
        if len(data) < 50:
            raise RuntimeError("secret detail")
        return real(data, limits)

    monkeypatch.setattr(images, "normalize", flaky)
    r = client.post(f"/api/cases/{cid}/photos", headers=OK,
                    files=[("files", ("a.jpg", make_image(), "image/jpeg")), ("files", ("b.jpg", b"x" * 10, "image/jpeg"))])
    assert r.status_code == 200
    res = r.json()["results"]
    assert [x["ok"] for x in res] == [True, False]
    assert "secret" not in r.text


def test_script_is_served_as_javascript(client):
    assert client.get("/static/app.js").headers["content-type"].startswith("text/javascript")
