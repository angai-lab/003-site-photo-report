"""受入条件 C1〜C9・C11〜C13(保存と業務の決まり)。"""
from __future__ import annotations

import io

import pytest
from PIL import Image
from pypdf import PdfReader

from conftest import CASE, make_image
from photo_report import images, store as store_mod
from photo_report.errors import AppError, Conflict, NotFound
from photo_report.store import Store, ledger_csv


def _all_files(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*") if p.is_file())


def test_c1_cases_do_not_mix(store):
    ids = []
    for n in range(3):
        c = store.create_case({**CASE, "site_name": f"現場{n}"})
        for k in range(2):
            got = store.add_photo(c["id"], make_image(color=(n * 80, k * 100, 50)), f"{n}-{k}.jpg")
            store.update_photo(c["id"], got["id"], {"caption": f"現場{n}の写真{k}"})
        ids.append(c["id"])
    for n, cid in enumerate(ids):
        case = store.get_case(cid)
        assert [p["caption"] for p in case["photos"]] == [f"現場{n}の写真0", f"現場{n}の写真1"]
        text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(store.draft_pdf(cid))).pages)
        assert f"現場{n}の写真0" in text
        for other in range(3):
            if other != n:
                assert f"現場{other}の写真" not in text
        # 別の案件の写真は、IDが分かっていても取り出せない
        other_fid = store.get_case(ids[(n + 1) % 3])["photos"][0]["file_id"]
        with pytest.raises(NotFound):
            store.image_bytes(cid, other_fid)


def test_c2_orientation_is_applied_and_removed(store):
    c = store.create_case(CASE)
    # 向き6 = 「右へ90度回して見る」。左上の赤い印は、補正後は右上に来る
    got = store.add_photo(c["id"], make_image(size=(400, 200), orientation=6, mark=True), "r.jpg")
    im = Image.open(io.BytesIO(store.image_bytes(c["id"], got["file_id"])))
    assert im.size == (200, 400)
    r, g, b = im.getpixel((190, 10))
    assert r > 200 and g < 80
    assert im.getexif().get(0x0112) is None


def test_c3_no_location_anywhere(store, ready):
    cid = ready
    got = store.add_photo(cid, make_image(gps=True), "gps.jpg")
    store.update_photo(cid, got["id"], {"caption": "位置情報つき"})
    for thumb in (False, True):
        ex = Image.open(io.BytesIO(store.image_bytes(cid, got["file_id"], thumb=thumb))).getexif()
        assert len(ex) == 0 and not ex.get_ifd(0x8825)
    body = store.draft_pdf(cid)
    assert b"TestPhone" not in body and b"GPS" not in body
    for img in (i for pg in PdfReader(io.BytesIO(body)).pages for i in pg.images):
        assert b"TestPhone" not in img.data and b"Exif" not in img.data[:64]


def test_c4_pdf_has_all_photos_in_order(store, ready):
    cid = ready
    store.approve(cid, "承認 花子")
    reader = PdfReader(io.BytesIO(store.version_file(cid, 1, "report.pdf")))
    text = "".join(pg.extract_text() for pg in reader.pages)
    assert text.index("説明1") < text.index("説明2")
    assert "テスト現場" in text and "第1版" in text
    assert sum(len(pg.images) for pg in reader.pages) == 2
    # ReportLab は使わなくても標準の Helvetica を資源に載せる。埋め込みを求めるのは、それ以外の全部
    embedded, plain = set(), set()
    for pg in reader.pages:
        for ref in pg["/Resources"].get("/Font", {}).values():
            f = ref.get_object()
            d = f["/DescendantFonts"][0].get_object() if "/DescendantFonts" in f else f
            desc = d.get("/FontDescriptor")
            (embedded if desc is not None and "/FontFile2" in desc.get_object() else plain).add(str(f["/BaseFont"]))
    assert any("NotoSansJP" in n for n in embedded)
    assert plain <= {"/Helvetica"}


def test_c4_many_photos_paginate(store, settings):
    big = Store(type(settings)(data_dir=settings.data_dir.parent / "many"))
    big.put_settings({"company": "x", "contact": ""})
    c = big.create_case({**CASE, "per_page": 6})
    for k in range(20):
        got = big.add_photo(c["id"], make_image(color=(k * 10, 100, 100), size=(320, 240)), f"{k}.jpg")
        big.update_photo(c["id"], got["id"], {"caption": f"写真その{k + 1:02d}"})
    reader = PdfReader(io.BytesIO(big.draft_pdf(c["id"])))
    assert sum(len(pg.images) for pg in reader.pages) == 20
    assert len(reader.pages) == big.get_case(c["id"])["pages"]
    text = "".join(pg.extract_text() for pg in reader.pages)
    assert all(f"写真その{k + 1:02d}" in text for k in range(20))
    assert f"{len(reader.pages)} / {len(reader.pages)}" in text


def test_c5_same_version_same_bytes(store, ready):
    cid = ready
    store.approve(cid, "承認 花子")
    a = store.version_file(cid, 1, "report.pdf")
    assert a == store.version_file(cid, 1, "report.pdf")
    assert len(store.get_case(cid)["versions"]) == 1
    with pytest.raises(Conflict):
        store.approve(cid, "承認 花子")  # 何も変えていないのに、もう一度は承認できない
    assert len(store.get_case(cid)["versions"]) == 1


def test_c6_old_version_survives_edits(store, ready):
    cid = ready
    store.approve(cid, "承認 花子")
    v1_pdf, v1_csv = store.version_file(cid, 1, "report.pdf"), store.version_file(cid, 1, "ledger.csv")
    case = store.get_case(cid)
    assert case["status"]["state"] == "approved"
    first, second = case["photos"]
    store.update_photo(cid, first["id"], {"caption": "書き直した説明"})
    store.rotate_photo(cid, second["id"])
    store.remove_photo(cid, first["id"])
    assert store.get_case(cid)["status"]["state"] == "changed"
    assert store.version_file(cid, 1, "report.pdf") == v1_pdf
    assert store.version_file(cid, 1, "ledger.csv") == v1_csv
    # 第1版が使っている写しは、外したり回したりしても残っている
    for p in (first, second):
        assert store.image_bytes(cid, p["file_id"])
    store.approve(cid, "承認 花子")
    assert [v["version_no"] for v in store.get_case(cid)["versions"]] == [2, 1]
    assert store.version_file(cid, 1, "report.pdf") == v1_pdf


@pytest.mark.parametrize("data,code", [
    (b"", "empty"),
    (b"this is not an image", "not_image"),
    (make_image(size=(800, 600))[:-900], "broken"),
    (make_image(size=(2100, 2100)), "too_many_pixels"),
    (b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", "heic"),
    (make_image(fmt="GIF"), "format"),
])
def test_c7_bad_files_are_rejected(store, settings, data, code):
    c = store.create_case(CASE)
    before = _all_files(settings.data_dir / "cases")
    with pytest.raises(AppError) as e:
        store.add_photo(c["id"], data, "x.jpg")
    assert e.value.code == code
    assert _all_files(settings.data_dir / "cases") == before
    assert store.get_case(c["id"])["photos"] == []


def test_c7_too_large_and_too_many(store, settings):
    c = store.create_case(CASE)
    with pytest.raises(AppError) as e:
        store.add_photo(c["id"], b"\xff\xd8" + b"0" * (2 * 1024 * 1024), "big.jpg")
    assert e.value.code == "too_large"
    for k in range(5):
        store.add_photo(c["id"], make_image(), f"{k}.jpg")
    with pytest.raises(AppError) as e:
        store.add_photo(c["id"], make_image(), "6.jpg")
    assert e.value.code == "too_many"
    assert len(store.get_case(c["id"])["photos"]) == 5


def test_c7_extension_is_not_trusted(store):
    c = store.create_case(CASE)
    # 名前は .txt でも、中身が PNG なら受け付ける。名前が .jpg でも、中身が違えば断る
    got = store.add_photo(c["id"], make_image(fmt="PNG"), "memo.txt")
    assert Image.open(io.BytesIO(store.image_bytes(c["id"], got["file_id"]))).format == "JPEG"
    with pytest.raises(AppError):
        store.add_photo(c["id"], b"<html><script>alert(1)</script></html>", "photo.jpg")


def test_c8_issues_block_approval(store):
    store.put_settings({"company": "", "contact": ""})
    c = store.create_case({"site_name": "", "client_name": "", "work_date": "", "worker": "", "summary": "", "per_page": 4})
    fields = {i["field"] for i in store.get_case(c["id"])["issues"]}
    assert {"site_name", "client_name", "work_date", "worker", "summary", "settings", "photos"} <= fields
    store.put_settings({"company": "テスト設備(架空)", "contact": ""})
    store.update_case(c["id"], CASE)
    got = store.add_photo(c["id"], make_image(), "a.jpg")
    issues = store.get_case(c["id"])["issues"]
    assert [i["field"] for i in issues] == [f"photo:{got['file_id']}"]
    with pytest.raises(Conflict) as e:
        store.approve(c["id"], "承認 花子")
    assert e.value.code == "issues" and store.get_case(c["id"])["versions"] == []
    store.update_photo(c["id"], got["id"], {"caption": "説明"})
    assert store.get_case(c["id"])["issues"] == []
    with pytest.raises(AppError):
        store.approve(c["id"], "  ")  # 承認者の名前は必須
    store.approve(c["id"], "承認 花子")


@pytest.mark.parametrize("bad", ["../C-0001", "C-0001/../..", "..", "C-1", "c-0001", "C-0001\x00", "", "C-0001/x"])
def test_c9_case_id_cannot_escape(store, bad):
    store.create_case(CASE)
    for call in (lambda: store.get_case(bad), lambda: store.image_bytes(bad, "0" * 32),
                 lambda: store.add_photo(bad, make_image(), "a.jpg"), lambda: store.draft_pdf(bad)):
        with pytest.raises(NotFound):
            call()


@pytest.mark.parametrize("bad", ["../../photo-report", "..%2f..", "0" * 31, "0" * 33, "G" * 32, "0" * 32 + "/../x"])
def test_c9_file_id_cannot_escape(store, ready, settings, bad):
    with pytest.raises(NotFound):
        store.image_bytes(ready, bad)
    with pytest.raises(NotFound):
        store.version_file(ready, 1, "../../photo-report.sqlite3")


def test_c9_original_name_is_not_used_as_path(store, settings):
    c = store.create_case(CASE)
    store.add_photo(c["id"], make_image(), "../../../evil.jpg")
    files = _all_files(settings.data_dir)
    assert not any("evil" in f for f in files)
    assert store.get_case(c["id"])["photos"][0]["orig_name"] == "evil.jpg"


def test_c11_ledger_neutralizes_formulas(store, ready):
    cid = ready
    p = store.get_case(cid)["photos"][0]
    store.update_photo(cid, p["id"], {"caption": "=HYPERLINK(\"http://example.invalid\")"})
    store.add_photo(cid, make_image(color=(1, 2, 3)), "+cmd.jpg")
    store.update_photo(cid, store.get_case(cid)["photos"][2]["id"], {"caption": "@x"})
    store.approve(cid, "承認 花子")
    csv_text = store.version_file(cid, 1, "ledger.csv").decode("utf-8-sig")
    rows = csv_text.split("\r\n")
    assert rows[0].startswith("番号,区分,説明")
    assert "\"'=HYPERLINK" in rows[1] and ",'+cmd.jpg," in rows[3] and ",'@x," in rows[3]


def test_c12_failed_photo_insert_leaves_nothing(store, settings, monkeypatch):
    c = store.create_case(CASE)
    before = _all_files(settings.data_dir / "cases")
    real = store_mod._now
    calls = {"n": 0}

    def boom():
        calls["n"] += 1
        raise RuntimeError("disk full (simulated)")

    monkeypatch.setattr(store_mod, "_now", boom)
    with pytest.raises(RuntimeError):
        store.add_photo(c["id"], make_image(), "a.jpg")
    monkeypatch.setattr(store_mod, "_now", real)
    assert calls["n"] >= 1
    assert _all_files(settings.data_dir / "cases") == before
    assert store.get_case(c["id"])["photos"] == []


def test_c12_failed_approval_leaves_nothing(store, ready, settings, monkeypatch):
    cid = ready
    before = _all_files(settings.data_dir / "cases")

    def boom(snap):
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(store_mod, "ledger_csv", boom)
    with pytest.raises(OSError):
        store.approve(cid, "承認 花子")
    monkeypatch.undo()
    assert _all_files(settings.data_dir / "cases") == before
    case = store.get_case(cid)
    assert case["versions"] == [] and case["status"]["state"] == "draft"
    store.approve(cid, "承認 花子")  # 失敗のあとでも、やり直せば第1版になる
    assert [v["version_no"] for v in store.get_case(cid)["versions"]] == [1]


def test_c13_draft_pdf_is_deterministic(store, ready):
    assert store.draft_pdf(ready) == store.draft_pdf(ready)


def test_normalize_is_deterministic_and_shrinks(settings):
    data = make_image(size=(1800, 1200))
    lim = type(settings.limits)(long_side=800, thumb_side=200)
    a, b = images.normalize(data, lim), images.normalize(data, lim)
    assert a.jpeg == b.jpeg and (a.width, a.height) == (800, 533)
    assert max(Image.open(io.BytesIO(a.thumb)).size) == 200


def test_reorder_and_stale_list(store, ready):
    cid = ready
    ids = [p["id"] for p in store.get_case(cid)["photos"]]
    store.reorder(cid, ids[::-1])
    assert [p["id"] for p in store.get_case(cid)["photos"]] == ids[::-1]
    with pytest.raises(Conflict):
        store.reorder(cid, ids[:1])


def test_delete_case_rules(store, ready, settings):
    with_version = ready
    store.approve(with_version, "承認 花子")
    with pytest.raises(Conflict):
        store.delete_case(with_version)
    c = store.create_case(CASE)
    store.add_photo(c["id"], make_image(), "a.jpg")
    store.delete_case(c["id"])
    assert not (settings.data_dir / "cases" / c["id"]).exists()
    with pytest.raises(NotFound):
        store.get_case(c["id"])


def test_schema_mismatch_stops(settings, store):
    import sqlite3
    db = sqlite3.connect(settings.db_path)
    db.execute("UPDATE meta SET value='999' WHERE key='schema'")
    db.commit(); db.close()
    with pytest.raises(AppError) as e:
        Store(settings)
    assert e.value.code == "schema"


def test_too_long_text_is_refused_not_cut(store):
    c = store.create_case(CASE)
    got = store.add_photo(c["id"], make_image(), "a.jpg")
    with pytest.raises(AppError) as e:
        store.update_photo(c["id"], got["id"], {"caption": "あ" * 101})
    assert e.value.code == "too_long"
    store.update_photo(c["id"], got["id"], {"caption": "あ" * 100})
    # いちばん長い説明でも、PDF に全文が載る(「…」で切られない)
    text = "".join(pg.extract_text() for pg in PdfReader(io.BytesIO(store.draft_pdf(c["id"]))).pages)
    assert text.count("あ") == 100 and "…" not in text


def test_longest_summary_is_printed_in_full(store, ready):
    # 概要は上限いっぱいでも、切らずに全文を載せる(見出しが伸びた分、写真は次のページへ送る)
    store.update_case(ready, {"summary": "概" * 600})
    reader = PdfReader(io.BytesIO(store.draft_pdf(ready)))
    text = "".join(pg.extract_text() for pg in reader.pages)
    assert text.count("概") == 600 + 1  # 見出しの「作業の概要」の1文字を足す
    assert sum(len(pg.images) for pg in reader.pages) == 2
    assert len(reader.pages) == store.get_case(ready)["pages"]


def test_long_header_values_are_printed_in_full(store, ready):
    # 上限いっぱいの現場名・客先名・担当・発行者・連絡先も、切らずに全部載せる(「…」で省かない)
    store.put_settings({"company": "社" * 120, "contact": "連" * 120})
    store.update_case(ready, {"site_name": "現" * 80, "client_name": "客" * 80, "worker": "担" * 80})
    reader = PdfReader(io.BytesIO(store.draft_pdf(ready)))
    first = (reader.pages[0].extract_text() or "").replace("\n", "").replace(" ", "")
    for ch, n in (("現", 80), ("客", 80 + 1), ("担", 80 + 2), ("連", 120)):  # 項目名の「客先」「担当」(見出しと確認欄)の分を足す
        assert first.count(ch) == n, ch
    assert first.count("社") >= 120  # 発行者は見出しに全文。フッターの短い表記にも出る
    assert len(reader.pages) == store.get_case(ready)["pages"]


def test_comment_fields_are_not_carried_over(store, settings):
    # JPEG のコメント欄や PNG の文字欄(機器やアプリが書くメモ)を、写しにも PDF にも残さない
    buf = io.BytesIO()
    Image.new("RGB", (320, 240), (90, 120, 150)).save(buf, format="JPEG", comment=b"SECRET-CAMERA-NOTE")
    assert b"SECRET-CAMERA-NOTE" in buf.getvalue()
    c = store.create_case(CASE)
    got = store.add_photo(c["id"], buf.getvalue(), "a.jpg")
    store.rotate_photo(c["id"], got["id"])
    for p in (settings.data_dir / "cases").rglob("*"):
        if p.is_file():
            assert b"SECRET-CAMERA-NOTE" not in p.read_bytes(), p.name
    assert b"SECRET-CAMERA-NOTE" not in store.draft_pdf(c["id"])


def test_c7_oversized_pixels_are_refused_at_open(settings, monkeypatch):
    # Pillow 自身の上限を超える画像は、開く時点で断る(思わぬ例外にしない)
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 100)
    with pytest.raises(AppError) as e:
        images.normalize(make_image(size=(64, 64)), settings.limits)
    assert e.value.code == "too_many_pixels"


def test_wrap_never_overflows_by_more_than_one_character():
    from photo_report import pdf
    from reportlab.pdfbase import pdfmetrics

    pdf._fonts()
    for text in ("あ" * 25 + "ー" * 30, "ー" * 60, "…" * 70, "株式会社" + "." * 79):
        for ln in pdf.wrap(text, pdf._R, 10, 180):
            assert pdfmetrics.stringWidth(ln[:-1], pdf._R, 10) <= 180, ln


def test_c8_summary_that_does_not_fit_blocks_approval(store, ready):
    # 文字数の上限内でも、改行の多い概要は1ページ目からはみ出す。欠けたまま承認させない
    store.update_case(ready, {"summary": "\n".join(["点検しました。"] * 60)})
    assert any(i["field"] == "summary" for i in store.get_case(ready)["issues"])
    with pytest.raises(Conflict):
        store.approve(ready, "承認 花子")
    store.update_case(ready, {"summary": "\n".join(["点検しました。"] * 5)})
    assert store.approve(ready, "承認 花子") == {"version_no": 1}


def test_c12_leftover_version_folder_does_not_block_approval(store, ready, settings):
    # 前回の承認が記録の直前で止まり、フォルダだけ残った場合でも、次の承認が通る
    left = settings.data_dir / "cases" / ready / "versions" / "v1"
    left.mkdir(parents=True)
    (left / "report.pdf").write_bytes(b"leftover")
    assert store.approve(ready, "承認 花子") == {"version_no": 1}
    assert store.version_file(ready, 1, "report.pdf").startswith(b"%PDF")
